"""HCP Client server (runs on the receiving side, e.g. the AF Server).

HCP standard API (``/hcp/v1``) — what any Relay talks to:

  GET  /hcp/v1/protocol                     protocol info (no auth)
  GET  /hcp/v1/health                       health check (no auth)
  POST /hcp/v1/packages                     upload a package (raw body)
  GET  /hcp/v1/packages/{upload_id}         upload record + validation result
  POST /hcp/v1/packages/{upload_id}/validate
  POST /hcp/v1/packages/{upload_id}/compatibility   {"action": "auto|install|update|import"}
  POST /hcp/v1/deployments                  {"upload_id", "action"} -> install / update / import
  GET  /hcp/v1/deployments                  deployment history
  GET  /hcp/v1/deployments/{id}             deployment status + result + errors
  GET  /hcp/v1/installed                    installed registry

Implementation management API (``/api/client``) — used by this Client's own UI:

  GET  /api/client/overview   GET /api/client/uploads   GET /api/client/files?path=services/<id>

Installed services are served at ``/apps/<id>/`` and materials at
``/materials/<id>/`` straight from the install root, so they keep running
with no Provider or Relay reachable.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from hcp import __version__  # noqa: E402
from hcp.registry import protocol_info  # noqa: E402
from hcp.web import App, HttpError, Response, load_config, new_token, resolve_path, resolve_secret, serve  # noqa: E402

from client.engine import Engine, EngineError  # noqa: E402

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")


def build_app(cfg: dict) -> tuple[App, Engine]:
    data_dir = resolve_path(cfg, cfg["data_dir"])
    install_root = resolve_path(cfg, cfg.get("install_root", os.path.join(cfg["data_dir"], "installed")))
    os.makedirs(data_dir, exist_ok=True)
    engine = Engine(data_dir, install_root, int(cfg.get("keep_backups", 3)))
    token = resolve_secret(cfg, "auth_token")
    if not token and not cfg.get("allow_no_auth"):
        raise SystemExit("client config: auth_token (or auth_token_env / auth_token_file) is required")
    log = resolve_path(cfg, cfg["access_log"]) if cfg.get("access_log") else os.path.join(data_dir, "access.log")
    app = App("Client", resolve_path(cfg, cfg["web_dir"]) if cfg.get("web_dir") else WEB_DIR, token, log)
    max_upload = int(float(cfg.get("max_upload_mb", 512)) * 1024 * 1024)
    name = cfg.get("instance_name", "HCP Client")

    def guard(fn):
        def inner(req):
            try:
                return fn(req)
            except EngineError as exc:
                body = {"ok": False, "error": {"code": exc.code, "message": exc.message}}
                if exc.record:
                    body.update(exc.record)
                return Response(exc.status, body)
        return inner

    @app.route("GET", "/hcp/v1/protocol", auth=False)
    def protocol(req):
        return {**protocol_info("client"), "instance": name,
                "capabilities": ["upload", "validate", "compatibility", "install", "update", "import",
                                 "installed-registry", "deployment-status", "deployment-result"],
                "max_upload_bytes": max_upload}

    @app.route("GET", "/hcp/v1/health", auth=False)
    def health(req):
        return {"ok": True, "status": "up", "instance": name, "implementation": f"hcp-client/{__version__}"}

    @app.route("POST", "/hcp/v1/packages")
    @guard
    def upload(req):
        fd, tmp = tempfile.mkstemp(dir=os.path.join(engine.data, "uploads"), suffix=".part")
        os.close(fd)
        try:
            req.body_stream_to(tmp, max_upload)
            expected = (req.headers.get("X-HCP-Package-SHA256") or "").strip().lower() or None
            meta = engine.receive(tmp, req.headers.get("X-HCP-Package-Name"), expected)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        if not meta["validation"]["ok"]:
            return Response(422, {"ok": False, "error": {"code": meta["validation"]["code"],
                                                         "message": "package failed validation",
                                                         "details": meta["validation"]["errors"]}, **meta})
        return Response(201, {"ok": True, **meta})

    @app.route("GET", "/hcp/v1/packages/{upload_id}")
    @guard
    def get_upload(req):
        return {"ok": True, **engine.upload_meta(req.params["upload_id"])}

    @app.route("POST", "/hcp/v1/packages/{upload_id}/validate")
    @guard
    def validate(req):
        res = engine.validate(req.params["upload_id"])
        return Response(200 if res["ok"] else 422, {"ok": res["ok"], "validation": res})

    @app.route("POST", "/hcp/v1/packages/{upload_id}/compatibility")
    @guard
    def compatibility(req):
        action = req.json().get("action", "auto")
        res = engine.compatibility(req.params["upload_id"], action)
        return Response(200 if res["compatible"] else 422, {"ok": res["compatible"], "compatibility": res})

    @app.route("POST", "/hcp/v1/deployments")
    @guard
    def deploy(req):
        body = req.json()
        action = body.get("action", "auto")
        if action not in ("auto", "install", "update", "import"):
            raise HttpError(400, "E_BAD_REQUEST", "action must be auto | install | update | import")
        if not isinstance(body.get("upload_id"), str):
            raise HttpError(400, "E_BAD_REQUEST", "upload_id is required")
        rec = engine.deploy(body["upload_id"], action, req.headers.get("X-HCP-Requested-By"))
        status = {"succeeded": 201, "rejected": 422}.get(rec["status"], 500)
        return Response(status, {"ok": rec["status"] == "succeeded", "deployment": rec})

    @app.route("GET", "/hcp/v1/deployments")
    @guard
    def deployments(req):
        return {"ok": True, "deployments": engine.list_deployments(int(req.arg("limit", "50")))}

    @app.route("GET", "/hcp/v1/deployments/{dep_id}")
    @guard
    def deployment(req):
        return {"ok": True, "deployment": engine.deployment(req.params["dep_id"])}

    @app.route("GET", "/hcp/v1/installed")
    @guard
    def installed(req):
        return {"ok": True, **engine.installed_view()}

    # ---- implementation management API (not part of the HCP standard) ----
    @app.route("GET", "/api/client/overview")
    @guard
    def overview(req):
        view = engine.installed_view()
        deps = engine.list_deployments(200)
        return {"ok": True, "instance": name, "implementation": f"hcp-client/{__version__}",
                "protocol": protocol_info("client"), **view,
                "counts": {k: len(view[k]) for k in ("services", "modules", "materials")},
                "deployments": {"total": len(deps), "succeeded": sum(d["status"] == "succeeded" for d in deps),
                                "rejected": sum(d["status"] == "rejected" for d in deps),
                                "failed": sum(d["status"] == "failed" for d in deps)}}

    @app.route("GET", "/api/client/uploads")
    @guard
    def uploads(req):
        return {"ok": True, "uploads": engine.list_uploads(int(req.arg("limit", "50")))}

    @app.route("GET", "/api/client/files")
    @guard
    def files(req):
        rel = req.arg("path", "")
        parts = rel.split("/")
        if len(parts) != 2 or parts[0] not in ("services", "modules", "materials") or not parts[1]:
            raise HttpError(400, "E_BAD_REQUEST", "path must be services/<id>, modules/<id> or materials/<id>")
        reg = engine.registry()
        if parts[1] not in reg[parts[0]]:
            raise HttpError(404, "E_NOT_FOUND", "not installed")
        return {"ok": True, "path": rel, "files": engine.file_index(rel)}

    def app_dir(rest: str):
        sid, _, sub = rest.partition("/")
        d = engine.service_dir(sid)
        return (d, sub) if d else (None, None)

    def material_dir(rest: str):
        mid, _, sub = rest.partition("/")
        d = engine.material_dir(mid)
        return (d, sub) if d else (None, None)

    app.mount("/apps/", app_dir)
    app.mount("/materials/", material_dir)
    return app, engine


def init_config(a) -> int:
    if os.path.exists(a.out) and not a.force:
        print(f"{a.out} exists (use --force)", file=sys.stderr)
        return 2
    token_file = os.path.join(os.path.dirname(os.path.abspath(a.out)), a.token_file)
    with open(token_file, "w", encoding="utf-8") as fh:
        fh.write(new_token() + "\n")
    os.chmod(token_file, 0o600)
    cfg = {"instance_name": a.name, "host": a.host, "port": a.port, "data_dir": a.data_dir,
           "auth_token_file": a.token_file, "max_upload_mb": 512, "keep_backups": 3}
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)
    print(f"wrote {a.out} and {token_file} (keep the token secret; give it only to the Relay that serves this Client)")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="hcp-client", description="HCP Client server")
    sub = p.add_subparsers(dest="cmd")
    r = sub.add_parser("run", help="start the server")
    r.add_argument("--config", required=True)
    r.add_argument("--host")
    r.add_argument("--port", type=int)
    i = sub.add_parser("init-config", help="write a config file and a random token")
    i.add_argument("--out", required=True)
    i.add_argument("--host", required=True)
    i.add_argument("--port", type=int, required=True)
    i.add_argument("--data-dir", dest="data_dir", required=True)
    i.add_argument("--name", default="HCP Client")
    i.add_argument("--token-file", dest="token_file", default="client.token")
    i.add_argument("--force", action="store_true")
    a = p.parse_args(argv)
    if a.cmd == "init-config":
        return init_config(a)
    if a.cmd != "run":
        p.print_help()
        return 2
    cfg = load_config(a.config, ("host", "port", "data_dir"))
    app, _ = build_app(cfg)
    serve(app, a.host or cfg["host"], a.port if a.port is not None else int(cfg["port"]), f"HCP Client ({cfg.get('instance_name', '')})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
