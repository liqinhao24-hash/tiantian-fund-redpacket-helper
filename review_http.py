"""Review-only endpoints. Use the same origin and local token checks as the dashboard."""
import json

import channel

ASSETS = {"/security":("security.html","text/html; charset=utf-8"),
          "/security.js":("security.js","text/javascript; charset=utf-8"),
          "/security.css":("security.css","text/css; charset=utf-8"),
          "/review-badge.js":("review-badge.js","text/javascript; charset=utf-8")}


def sample():
    return dict(demo=True, running=False, online=False, last=1781053200, next=1781139600,
                checked=4,total=4,catalog={},issues=[],history=[dict(at=1781053200,count=4,found=1,issues=0)],
                items=[dict(name="DEMO_HOLDING",version="1.2.8",previous="0a"*32,sha256="1a"*32,manifest="2b"*32,
                            files=["SKILL.md","examples/holding_list.example.json"],hosts=[],
                            scripts=False,flags=[],failed=False,id="sample",verdict="pending",
                            note="演示数据。未收到项目签名报告，保留原版本。",approved=None,
                            **{"from":"1.2.7"})])


def reply(handler, *, demo=False):
    action = handler.path.removeprefix("/api/reviews/")
    try:
        if handler.command == "GET":
            if action != "status":
                return handler.reply(404)
            body = {}
        else:
            if demo:
                return handler.reply(403)
            if action not in ("check","import","approve","revoke"):
                return handler.reply(404)
            length = int(handler.headers.get("Content-Length","0"))
            if not (0 < length <= 131072) or handler.headers.get_content_type() != "application/json":
                return handler.reply(400)
            handler.connection.settimeout(15)
            body = json.loads(handler.rfile.read(length))
            if not isinstance(body,dict):
                return handler.reply(400)
        if demo:
            result = sample()
        elif channel.ACTIVE:
            result = channel.ask("review",action=action,body=body)
        else:
            # On Windows the loopback handler runs directly in the supervisor.
            import review_center
            result = review_center.dispatch(action,body)
        return handler.reply(200,json.dumps(result,ensure_ascii=False).encode(),"application/json")
    except Exception:
        return handler.reply(409 if action != "status" else 503)
