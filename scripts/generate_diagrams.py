"""Writes docs/diagrams/architecture.drawio (9 pages). Run: python scripts/generate_diagrams.py
Export: draw.io -x -f png -p <page, from 1> -o docs/diagrams/<n>.png docs/diagrams/architecture.drawio
"""

import pathlib
from xml.sax.saxutils import escape

OUT = pathlib.Path(__file__).resolve().parent.parent / "docs" / "diagrams" / "architecture.drawio"

# One color meaning on every page
OURS = "#1971C2"  # built in this repo
EXT = "#E8590C"  # outside systems and people's tools
DATA = "#2B8A3E"  # data stores, queues, caches
INFRA = "#495057"  # hosting, CI, network
RED = "#C92A2A"  # failure path
GREY = "#868E96"
FILL = {OURS: "#E7F5FF", EXT: "#FFF4E6", DATA: "#EBFBEE", INFRA: "#F1F3F5", RED: "#FFF5F5"}

# AWS architecture icon colors (official categories)
AWS_COMPUTE = "#ED7100"
AWS_DB = "#C925D1"
AWS_STORAGE = "#7AA116"
AWS_NET = "#8C4FFF"
AWS_SEC = "#DD344C"
AWS_MGMT = "#E7157B"
AWS_APP = "#E7157B"


class Page:
    def __init__(self, key, name, w=1500, h=900):
        self.key, self.name, self.w, self.h = key, name, w, h
        self.cells, self.n = [], 1

    def id(self):
        self.n += 1
        return f"{self.key}{self.n}"

    def add(self, style, value="", x=0, y=0, w=120, h=60, parent="1", edge=False, src=None, tgt=None, points=None):
        cid = self.id()
        a = f'id="{cid}" value="{escape(value, {chr(34): "&quot;"})}" style="{style}" parent="{parent}"'
        if edge:
            a += ' edge="1"' + (f' source="{src}"' if src else "") + (f' target="{tgt}"' if tgt else "")
            pts = ""
            if points:
                pts = '<Array as="points">' + "".join(f'<mxPoint x="{px}" y="{py}"/>' for px, py in points) + "</Array>"
            geo = f'<mxGeometry relative="1" as="geometry">{pts}</mxGeometry>'
        else:
            a += ' vertex="1"'
            geo = f'<mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/>'
        self.cells.append(f"<mxCell {a}>{geo}</mxCell>")
        return cid

    def title(self, text, sub=""):
        self.add("text;html=1;fontSize=20;fontStyle=1;align=left;verticalAlign=middle;", text, 40, 16, 1000, 32)
        if sub:
            self.add(
                "text;html=1;fontSize=12;fontColor=#495057;align=left;verticalAlign=middle;", sub, 40, 46, 1300, 22
            )

    def box(self, label, x, y, w, h, color, bold=False, size=12):
        return self.add(
            f"rounded=1;arcSize=8;html=1;whiteSpace=wrap;fillColor={FILL.get(color, '#FFFFFF')};strokeColor={color};"
            f"strokeWidth=1.5;fontSize={size};{'fontStyle=1;' if bold else ''}",
            label,
            x,
            y,
            w,
            h,
        )

    def db(self, label, x, y, w=120, h=74, color=DATA):
        return self.add(
            f"shape=cylinder3;boundedLbl=1;backgroundOutline=1;size=10;html=1;whiteSpace=wrap;fillColor={FILL[color]};"
            f"strokeColor={color};strokeWidth=1.5;fontSize=11;",
            label,
            x,
            y,
            w,
            h,
        )

    def queue(self, label, x, y, w=150, h=48):
        return self.add(
            f"shape=mxgraph.basic.layered_rect;dx=8;html=1;whiteSpace=wrap;fillColor={FILL[DATA]};strokeColor={DATA};"
            "strokeWidth=1.5;fontSize=11;",
            label,
            x,
            y,
            w,
            h,
        )

    def redis(self, label, x, y, size=54):
        # Official Redis logo shape from the draw.io "mscae" / "cisco" set is not stable; use the AWS ElastiCache icon.
        return self.aws("elasticache_for_redis", label, x, y, AWS_DB, size)

    def group(self, label, x, y, w, h, color, dashed=True):
        return self.add(
            f"rounded=1;arcSize=3;html=1;fillColor=none;{'dashed=1;' if dashed else ''}strokeColor={color};strokeWidth=2;"
            f"verticalAlign=top;align=left;spacingLeft=10;spacingTop=4;fontStyle=1;fontColor={color};fontSize=12;",
            label,
            x,
            y,
            w,
            h,
        )

    def aws_group(self, kind, label, x, y, w, h, stroke, dashed=False):
        icons = {
            "cloud": "group_aws_cloud_alt",
            "region": "group_region",
            "vpc": "group_vpc2",
            "public": "group_security_group",
            "private": "group_security_group",
            "az": None,
        }
        icon = icons.get(kind)
        style = (
            f"points=[];outlineConnect=0;html=1;whiteSpace=wrap;fontSize=12;fontStyle=1;container=1;collapsible=0;"
            f"recursiveResize=0;shape=mxgraph.aws4.group;grIcon=mxgraph.aws4.{icon};strokeColor={stroke};fillColor=none;"
            f"verticalAlign=top;align=left;spacingLeft=30;fontColor={stroke};{'dashed=1;' if dashed else 'dashed=0;'}"
            if icon
            else f"rounded=0;html=1;fillColor=none;dashed=1;strokeColor={stroke};verticalAlign=top;align=center;fontColor={stroke};fontSize=12;fontStyle=1;"
        )
        return self.add(style, label, x, y, w, h)

    def aws(self, res, label, x, y, color, size=54):
        return self.add(
            f"sketch=0;outlineConnect=0;fontColor=#232F3E;gradientColor=none;fillColor={color};strokeColor=#ffffff;dashed=0;"
            f"verticalLabelPosition=bottom;verticalAlign=top;align=center;html=1;fontSize=11;fontStyle=0;aspect=fixed;"
            f"shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.{res};labelBackgroundColor=#FFFFFF;",
            label,
            x,
            y,
            size,
            size,
        )

    def person(self, label, x, y):
        return self.add(
            "shape=umlActor;verticalLabelPosition=bottom;verticalAlign=top;html=1;outlineConnect=0;fontSize=12;"
            "strokeColor=#343A40;fillColor=#FFFFFF;",
            label,
            x,
            y,
            30,
            56,
        )

    def arrow(self, s, t, label="", color=GREY, dashed=False, points=None, both=False):
        return self.add(
            f"edgeStyle=orthogonalEdgeStyle;rounded=1;html=1;endArrow=block;endFill=1;strokeColor={color};strokeWidth=1.5;"
            f"fontSize=10;labelBackgroundColor=#FFFFFF;{'dashed=1;' if dashed else ''}{'startArrow=block;startFill=1;' if both else ''}",
            label,
            edge=True,
            src=s,
            tgt=t,
            points=points,
        )

    def line(self, s, t, label=""):
        return self.add(
            f"endArrow=none;html=1;strokeColor={GREY};fontSize=10;labelBackgroundColor=#FFFFFF;",
            label,
            edge=True,
            src=s,
            tgt=t,
        )

    def text(self, label, x, y, w=300, h=24, size=11, bold=False, color="#212529", align="left"):
        return self.add(
            f"text;html=1;whiteSpace=wrap;align={align};verticalAlign=middle;fontSize={size};fontColor={color};"
            f"{'fontStyle=1;' if bold else ''}",
            label,
            x,
            y,
            w,
            h,
        )

    def legend(self, x, y):
        self.text("Legend", x, y, 120, 20, 12, True)
        for i, (c, t) in enumerate(
            [
                (OURS, "Built in this repo"),
                (EXT, "Outside system / user tool"),
                (DATA, "Data store / queue / cache"),
                (INFRA, "Hosting / CI / network"),
                (RED, "Failure path"),
            ]
        ):
            self.add(
                f"rounded=1;html=1;fillColor={FILL[c]};strokeColor={c};strokeWidth=1.5;", "", x, y + 26 + i * 22, 16, 14
            )
            self.text(t, x + 24, y + 21 + i * 22, 190, 22, 11)

    def table(self, title, fields, x, y, color=DATA, w=240):
        h = 26 + 16 * len(fields)
        cid = self.add(
            f"swimlane;fontStyle=1;startSize=26;fillColor={FILL.get(color, '#fff')};strokeColor={color};html=1;fontSize=12;",
            title,
            x,
            y,
            w,
            h,
        )
        self.add(
            "text;html=1;align=left;verticalAlign=top;spacingLeft=6;fontSize=10;whiteSpace=wrap;",
            "<br>".join(fields),
            0,
            26,
            w,
            h - 26,
            parent=cid,
        )
        return cid

    def az(self, path, label, x, y, size=50):
        return self.add(
            f"image;aspect=fixed;html=1;points=[];align=center;fontSize=11;image=img/lib/azure2/{path}.svg;"
            "verticalLabelPosition=bottom;verticalAlign=top;labelBackgroundColor=#FFFFFF;",
            label,
            x,
            y,
            size,
            size,
        )

    def phone(self, label, x, y, color=OURS):
        return self.add(
            f"shape=mxgraph.android.phone2;strokeWidth=2;html=1;fillColor={FILL[color]};strokeColor={color};"
            "verticalLabelPosition=bottom;verticalAlign=top;fontSize=11;whiteSpace=wrap;",
            label,
            x,
            y,
            50,
            90,
        )

    def state(self, label, x, y, color=OURS, w=150, h=50):
        return self.add(
            f"rounded=1;arcSize=30;html=1;whiteSpace=wrap;fillColor={FILL[color]};strokeColor={color};fontSize=11;",
            label,
            x,
            y,
            w,
            h,
        )

    def dot(self, x, y):
        return self.add("ellipse;html=1;fillColor=#212529;strokeColor=none;", "", x, y, 20, 20)

    def xml(self):
        edges = [c for c in self.cells if 'edge="1"' in c]
        others = [c for c in self.cells if 'edge="1"' not in c]
        body = '<mxCell id="0"/><mxCell id="1" parent="0"/>' + "".join(edges + others)
        return (
            f'<diagram id="{self.key}" name="{escape(self.name)}"><mxGraphModel dx="{self.w}" dy="{self.h}" grid="1" gridSize="10" '
            f'guides="1" tooltips="1" connect="1" arrows="1" fold="1" page="1" pageScale="1" pageWidth="{self.w}" '
            f'pageHeight="{self.h}" math="0" shadow="0"><root>{body}</root></mxGraphModel></diagram>'
        )


pages = []


def msg(p, xs, a, b, label, y, color="#212529"):
    p.add(
        f"endArrow=block;endFill=1;html=1;strokeColor={color};fontSize=10;labelBackgroundColor=#FFFFFF;verticalAlign=bottom;fontColor={color};",
        label,
        edge=True,
    )
    p.cells[-1] = p.cells[-1].replace(
        '<mxGeometry relative="1" as="geometry"></mxGeometry>',
        f'<mxGeometry relative="1" as="geometry"><mxPoint x="{xs[a]}" y="{y}" as="sourcePoint"/><mxPoint x="{xs[b]}" y="{y}" as="targetPoint"/></mxGeometry>'
        if a != b
        # A call to itself: a short loop to the right of the lifeline.
        else f'<mxGeometry relative="1" as="geometry"><mxPoint x="{xs[a]}" y="{y - 8}" as="sourcePoint"/><mxPoint x="{xs[a]}" y="{y + 8}" as="targetPoint"/>'
        f'<Array as="points"><mxPoint x="{xs[a] + 40}" y="{y - 8}"/><mxPoint x="{xs[a] + 40}" y="{y + 8}"/></Array></mxGeometry>',
    )


def lifelines(p, cols, top=90, gap=270, x0=60, height=780):
    xs = []
    for i, (n, c) in enumerate(cols):
        x = x0 + i * gap
        xs.append(x + 90)
        p.box(f"<b>{n}</b>", x, top, 180, 40, c)
        p.add(
            f"line;strokeWidth=1;direction=south;html=1;dashed=1;strokeColor={GREY};", "", x + 89, top + 40, 2, height
        )
    return xs



# ---------- 1. Context ----------
p = Page("ctx", "1 System context", 1400, 640)
p.title("System context", "One hub between the company's systems and outside APIs: payments, CRM, accounting")
pay = p.box("Payments provider<br>(signed webhooks)", 60, 120, 210, 60, EXT)
crm = p.box("CRM API<br>(50 req/s limit)", 60, 260, 210, 60, EXT)
led = p.box("Accounting ledger API<br>(idempotency keys)", 60, 400, 210, 60, EXT)
hub = p.box("<b>Integration hub</b><br>exactly-once intake, workflows,<br>retries, DLQ, rate limits, audit", 520, 230, 300, 110, OURS, size=13)
ops = p.person("Operator", 1100, 130)
sub = p.box("Internal subscribers<br>(signed outbound webhooks)", 1040, 330, 230, 60, EXT)
p.arrow(pay, hub, "payment.succeeded")
p.arrow(hub, crm, "upsert customer")
p.arrow(hub, led, "create invoice")
p.arrow(ops, hub, "dead letters, replay, audit")
p.arrow(hub, sub, "invoice.created")
pages.append(p)

# ---------- 2. Containers ----------
p = Page("cont", "2 Containers", 1600, 860)
p.title("Containers", "Intake commits to an outbox; Temporal runs the durable work; connectors talk to providers")
prov = p.box("Providers<br>(simulated, hostile on purpose)", 30, 140, 200, 60, EXT)
kong = p.box("<b>Kong 3.9</b><br>routes, key-auth,<br>rate limits, request ids", 300, 130, 190, 80, EXT)
hub = p.box("<b>hub</b> (Rust, axum)<br>signature check, inbox,<br>operator API", 580, 130, 200, 80, OURS)
pg = p.db("PostgreSQL 17<br>inbox, DLQ, deliveries,<br>audit chain", 880, 120, 170, 100)
disp = p.box("<b>dispatcher</b> (TS)<br>LISTEN + sweep,<br>REJECT_DUPLICATE", 880, 330, 190, 80, OURS)
tmp = p.box("<b>Temporal</b><br>durable workflows,<br>retries, timers", 580, 330, 200, 80, EXT)
wrk = p.box("<b>worker</b> (TS)<br>paymentSync,<br>deliverWebhook", 580, 520, 200, 80, OURS)
con = p.box("<b>connectors</b> (Rust)<br>token buckets,<br>Retry-After, DTOs", 880, 520, 190, 80, OURS)
red = p.redis("Redis<br>token buckets", 950, 700)
ext = p.box("Provider APIs<br>CRM, ledger, subscribers", 1200, 530, 210, 60, EXT)
ops = p.person("Operator", 330, 330)
p.arrow(prov, kong, "signed webhook")
p.arrow(kong, hub, "/webhooks, /api")
p.arrow(hub, pg, "inbox + audit + NOTIFY<br>(one transaction)", color=DATA)
p.arrow(pg, disp, "NOTIFY / sweep", color=DATA)
p.arrow(disp, tmp, "start workflow<br>id = provider:event")
p.arrow(tmp, wrk, "tasks")
p.arrow(wrk, con, "activities (HTTP)")
p.arrow(con, red, "", color=DATA)
p.arrow(con, ext, "idempotency keys")
p.arrow(wrk, pg, "status, DLQ, audit", color=DATA, points=[(680, 650), (1130, 650), (1130, 170)])
p.arrow(ops, kong, "apikey", points=[(395, 260)])
pages.append(p)

# ---------- 3. Deployment ----------
p = Page("dep", "3 Deployment", 1500, 780)
p.title("Deployment on AWS", "deploy/terraform: ECS Fargate (ARM64) in private subnets, Temporal Cloud over mTLS")
p.aws_group("vpc", "VPC 10.60.0.0/16, 2 AZs", 40, 100, 1000, 640, AWS_NET)
p.aws("Elastic-Load-Balancing", "ALB (HTTPS, TLS 1.3)", 120, 150, AWS_NET)
p.group("private subnets", 80, 280, 920, 420, INFRA)
for i, (n, x) in enumerate([("kong x2", 130), ("hub x2", 300), ("connectors x2", 470), ("worker x2", 640), ("dispatcher x1", 810)]):
    p.aws("Fargate", n, x, 320, AWS_COMPUTE)
p.aws("RDS", "RDS PostgreSQL 17<br>Multi-AZ, encrypted", 300, 520, AWS_DB)
p.aws("ElastiCache", "ElastiCache Redis<br>2 nodes, TLS", 560, 520, AWS_DB)
p.aws("Secrets-Manager", "Secrets Manager", 820, 520, AWS_SEC)
p.aws("Elastic-Container-Registry", "ECR (scan on push)", 820, 150, AWS_COMPUTE)
p.aws("CloudWatch", "CloudWatch logs,<br>Container Insights", 600, 150, AWS_MGMT)
p.box("Temporal Cloud<br>namespace, mTLS", 1120, 330, 200, 60, EXT)
p.box("Providers' egress IPs<br>(allowed CIDRs)", 1120, 150, 200, 60, EXT)
pages.append(p)

# ---------- 4. Data flow ----------
p = Page("df", "4 Data flow", 1600, 560)
p.title("Data flow: one payment event", "Every arrow that writes is idempotent or deduplicated")
steps = [("signed webhook", EXT), ("verify HMAC + 5 min window", OURS), ("inbox INSERT<br>ON CONFLICT", DATA), ("NOTIFY -> dispatcher", OURS),
         ("workflow<br>provider:event", OURS), ("CRM upsert<br>(token bucket)", OURS), ("ledger invoice<br>Idempotency-Key", OURS), ("subscribers<br>signed, backoff", OURS)]
prev, bx = None, []
for i, (t, c) in enumerate(steps):
    b = p.box(t, 30 + i * 195, 160, 170, 70, c)
    bx.append(b)
    if prev:
        p.arrow(prev, b, "")
    prev = b
dup = p.box("duplicate -> 208,<br>no new work", 420, 330, 170, 60, INFRA)
dlq = p.box("permanent or exhausted<br>-> dead letter -> replay", 1170, 330, 210, 60, RED)
aud = p.db("audit chain", 640, 400, 120, 70)
p.arrow(bx[2], dup, "seen before")
p.arrow(bx[6], dlq, "422 / 8 attempts", color=RED)
p.arrow(bx[2], aud, "same tx", color=DATA)
pages.append(p)

# ---------- 5. Sequence ----------
p = Page("seq", "5 Sequence", 1900, 900)
p.title("Sequence: payment to invoice, with failure paths")
xs = lifelines(p, [("Provider", EXT), ("Kong", EXT), ("hub", OURS), ("Postgres", DATA), ("dispatcher", OURS), ("Temporal + worker", OURS), ("connectors", OURS)], gap=255, height=760)
y = 160
for a, b, label in [(0, 1, "POST /webhooks/payflow (signed)"), (1, 2, "rate limit ok, X-Request-ID"), (2, 2, "verify HMAC, timestamp"),
                    (2, 3, "INSERT inbox ON CONFLICT; audit; NOTIFY (1 tx)"), (2, 0, "200 (first) or 208 (duplicate)"),
                    (3, 4, "NOTIFY inbox"), (4, 5, "start paymentSync, REJECT_DUPLICATE"), (5, 6, "upsertCustomer"),
                    (6, 5, "200"), (5, 6, "createInvoice, Idempotency-Key payflow:evt"), (6, 5, "201 invoice"),
                    (5, 3, "status done + audit")]:
    msg(p, xs, a, b, label, y)
    y += 40
y += 10
p.text("<b>Failure paths</b>", 60, y, 300, 24, color=RED)
for a, b, label in [(6, 5, "429 Retry-After 1 -> retry in 1 s"), (6, 5, "500 after create -> retry, same key -> same invoice"),
                    (6, 5, "422 unsupported currency -> non-retryable"), (5, 3, "dead letter + audit; operator replay later")]:
    y += 36
    msg(p, xs, a, b, label, y, RED)
pages.append(p)

# ---------- 6. Use cases ----------
p = Page("uc", "6 Use cases", 1300, 640)
p.title("Use cases")
prov = p.person("Provider", 80, 170)
op = p.person("Operator", 80, 430)
sub = p.person("Subscriber", 1150, 300)
p.group("Integration hub", 300, 90, 700, 520, OURS)
uc = {}
for i, (k, label) in enumerate([("send", "Deliver a webhook (any number of times)"), ("sync", "Sync payment to CRM and ledger"),
                                ("dlq", "Inspect dead letters"), ("replay", "Replay after a fix"), ("audit", "Verify the audit chain"),
                                ("subs", "Subscribe to hub events"), ("recv", "Receive signed events")]):
    uc[k] = p.add("ellipse;whiteSpace=wrap;html=1;fillColor=#E7F5FF;strokeColor=#1971C2;fontSize=12;", label,
                  420 + (i % 2) * 260, 130 + (i // 2) * 120, 230, 60)
p.line(prov, uc["send"])
for k in ("dlq", "replay", "audit", "subs"):
    p.line(op, uc[k])
p.line(sub, uc["recv"])
pages.append(p)

# ---------- 7. Modules ----------
p = Page("mod", "7 Modules", 1400, 600)
p.title("Modules")
m = {}
for k, label, x, y, c in [("common", "rust/common<br>sign, verify, problem", 100, 380, OURS), ("hub", "rust/hub<br>intake, operator API", 100, 150, OURS),
                          ("con", "rust/connectors<br>buckets, relay, deliver", 400, 150, OURS), ("wf", "workflows/workflows.ts<br>paymentSync, deliverWebhook", 700, 150, OURS),
                          ("act", "workflows/activities.ts<br>retry semantics, DB writes", 700, 380, OURS), ("disp", "workflows/dispatcher.ts<br>outbox reader", 1000, 150, OURS),
                          ("prov", "providers/app.py<br>simulators", 1000, 380, EXT), ("sql", "db/schema.sql<br>inbox, DLQ, audit_append()", 400, 380, DATA)]:
    m[k] = p.box(label, x, y, 220, 60, c)
for a_, b_ in [("hub", "common"), ("con", "common"), ("hub", "sql"), ("act", "sql"), ("wf", "act"), ("disp", "wf"), ("act", "con")]:
    p.arrow(m[a_], m[b_], "")
pages.append(p)

# ---------- 8. Data model ----------
p = Page("erd", "8 Data model", 1500, 640)
p.title("Data model")
p.table("inbox", ["PK (provider, event_id)", "event_type, payload jsonb", "deliveries (times sent)", "workflow_id", "status, started_at"], 60, 100)
p.table("dead_letters", ["id", "kind, ref (1 open per ref)", "workflow_id, reason, attempts", "payload jsonb", "replayed_at, replay_workflow_id"], 380, 100, color=RED)
p.table("commands", ["id", "kind = replay", "payload", "started_at"], 700, 100)
p.table("subscriptions", ["id uuid", "url, secret", "event_types[]", "active"], 1020, 100)
p.table("deliveries", ["PK (subscription_id, event_key)", "attempts, status", "last_status, last_error"], 1020, 340)
p.table("audit_log", ["seq", "at, actor, action, subject", "detail jsonb", "prev_hash, hash (sha256 chain)"], 380, 380)
pages.append(p)

# ---------- 9. State machines ----------
p = Page("st", "9 State machines", 1400, 600)
p.title("State machines", "An inbound event, and an outbound delivery")
s0 = p.dot(40, 165)
rc = p.state("received", 90, 150)
ac = p.state("accepted (inbox)", 290, 150, DATA)
dp = p.state("duplicate: 208", 290, 50)
st = p.state("workflow started", 490, 150)
dn = p.state("done", 700, 90, DATA)
dd = p.state("dead (DLQ)", 700, 210, RED)
rp = p.state("replayed", 920, 210)
p.arrow(s0, rc, "")
p.arrow(rc, ac, "first")
p.arrow(rc, dp, "seen before")
p.arrow(ac, st, "dispatcher")
p.arrow(st, dn, "")
p.arrow(st, dd, "422 or 8 attempts", color=RED)
p.arrow(dd, rp, "operator")
p.arrow(rp, dn, "same keys", dashed=True, points=[(995, 115)])
t0 = p.dot(40, 445)
pe = p.state("pending (attempt n)", 90, 430)
wt = p.state("timer 2^n s", 330, 430)
dl = p.state("delivered", 560, 380, DATA)
de = p.state("dead after 10", 560, 490, RED)
p.arrow(t0, pe, "")
p.arrow(pe, wt, "5xx")
p.arrow(wt, pe, "", dashed=True, points=[(405, 520), (165, 520)])
p.arrow(pe, dl, "2xx")
p.arrow(pe, de, "4xx or last attempt", color=RED)
pages.append(p)

OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text('<mxfile host="generate_diagrams.py">' + "".join(pg.xml() for pg in pages) + "</mxfile>\n", encoding="utf-8")
print(f"{OUT}: {len(pages)} pages")
