resource "aws_ecs_cluster" "main" {
  name = var.name
  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}

resource "aws_cloudwatch_log_group" "apps" {
  name              = "/ecs/${var.name}"
  retention_in_days = 30
}

resource "aws_iam_role" "task_exec" {
  name = "${var.name}-task-exec"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "ecs-tasks.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy_attachment" "task_exec" {
  role       = aws_iam_role.task_exec.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy" "read_secret" {
  role = aws_iam_role.task_exec.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = [aws_secretsmanager_secret.app.arn] }]
  })
}

resource "aws_ecr_repository" "repo" {
  for_each             = toset(["rust", "workflows", "kong"])
  name                 = "${var.name}/${each.key}"
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration { scan_on_push = true }
}

locals {
  temporal = "${temporalcloud_namespace.hub.name}.${temporalcloud_namespace.hub.id}.tmprl.cloud:7233"
  services = {
    kong       = { repo = "kong", command = [], cpu = 512, memory = 1024, count = 2, port = 8000 }
    hub        = { repo = "rust", command = ["hub"], cpu = 512, memory = 1024, count = 2, port = 8080 }
    connectors = { repo = "rust", command = ["connectors"], cpu = 512, memory = 1024, count = 2, port = 8081 }
    worker     = { repo = "workflows", command = ["node", "dist/src/worker.js"], cpu = 1024, memory = 2048, count = 2, port = 0 }
    dispatcher = { repo = "workflows", command = ["node", "dist/src/dispatcher.js"], cpu = 256, memory = 512, count = 1, port = 0 }
  }
}

resource "aws_ecs_task_definition" "svc" {
  for_each                 = local.services
  family                   = "${var.name}-${each.key}"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = each.value.cpu
  memory                   = each.value.memory
  execution_role_arn       = aws_iam_role.task_exec.arn
  runtime_platform {
    cpu_architecture        = "ARM64"
    operating_system_family = "LINUX"
  }
  container_definitions = jsonencode([{
    name         = each.key
    image        = "${aws_ecr_repository.repo[each.value.repo].repository_url}:${var.image_tag}"
    command      = length(each.value.command) > 0 ? each.value.command : null
    essential    = true
    portMappings = each.value.port > 0 ? [{ containerPort = each.value.port }] : []
    environment = [
      { name = "TEMPORAL_ADDRESS", value = local.temporal },
      { name = "REDIS_URL", value = "rediss://${aws_elasticache_replication_group.redis.primary_endpoint_address}:6379" },
    ]
    secrets = [{ name = "DATABASE_URL", valueFrom = "${aws_secretsmanager_secret.app.arn}:DATABASE_URL::" }]
    logConfiguration = {
      logDriver = "awslogs"
      options   = { awslogs-group = aws_cloudwatch_log_group.apps.name, awslogs-region = var.region, awslogs-stream-prefix = each.key }
    }
  }])
}

resource "aws_service_discovery_private_dns_namespace" "ns" {
  name = "hub.internal"
  vpc  = aws_vpc.main.id
}

resource "aws_service_discovery_service" "svc" {
  for_each = { for k, v in local.services : k => v if v.port > 0 }
  name     = each.key
  dns_config {
    namespace_id = aws_service_discovery_private_dns_namespace.ns.id
    dns_records {
      ttl  = 10
      type = "A"
    }
  }
}

resource "aws_ecs_service" "svc" {
  for_each        = local.services
  name            = each.key
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.svc[each.key].arn
  desired_count   = each.value.count
  launch_type     = "FARGATE"
  network_configuration {
    subnets         = aws_subnet.private[*].id
    security_groups = [aws_security_group.apps.id]
  }
  dynamic "service_registries" {
    for_each = each.value.port > 0 ? [1] : []
    content { registry_arn = aws_service_discovery_service.svc[each.key].arn }
  }
  dynamic "load_balancer" {
    for_each = each.key == "kong" ? [1] : []
    content {
      target_group_arn = aws_lb_target_group.kong.arn
      container_name   = "kong"
      container_port   = 8000
    }
  }
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
}

resource "aws_lb" "edge" {
  name                       = var.name
  load_balancer_type         = "application"
  subnets                    = aws_subnet.public[*].id
  security_groups            = [aws_security_group.alb.id]
  drop_invalid_header_fields = true
}

resource "aws_lb_target_group" "kong" {
  name        = "${var.name}-kong"
  port        = 8000
  protocol    = "HTTP"
  target_type = "ip"
  vpc_id      = aws_vpc.main.id
  health_check {
    path    = "/webhooks"
    matcher = "404,405" # Kong answers GET /webhooks with 404 (route is POST-only): alive
  }
}

resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.edge.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = var.acm_certificate_arn
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.kong.arn
  }
}

output "edge_dns" {
  value = aws_lb.edge.dns_name
}
