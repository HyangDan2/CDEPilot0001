"""HCP Relay server (runs on the Enterprise Cloud PC).

Implementation API (``/api/relay``) used by the Relay's own UI. The Relay UI
never calls a Client directly: every Client call goes through the Relay
backend's Common HCP API Connector.

  GET  /api/relay/info
  GET  /api/relay/targets                      POST /api/relay/targets {name, url, token}
  POST /api/relay/targets/{name}/check         connection, protocol, installed versions
  GET  /api/relay/targets/{name}/deployments
  POST /api/relay/manual/upload                Manual Relay: raw package body (X-HCP-File-Name, X-HCP-Package-SHA256)
  GET  /api/relay/path/config
  POST /api/relay/path/check   {path}          Path Relay: access check
  POST /api/relay/path/list    {path}          Path Relay: list .hcp packages
  POST /api/relay/path/stage   {path, file}    Path Relay: read a package into the Relay
  GET  /api/relay/staged  GET /api/relay/staged/{id}
  POST /api/relay/jobs  {staged_id, target, action, mode: check|deliver}
  GET  /api/relay/jobs  GET /api/relay/jobs/{id}
  GET  /api/relay/health (no auth)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from urllib.parse import unquote

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from hcp import PROTOCOL_VERSION, SUPPORTED_PROTOCOL_VERSIONS, __version__  # noqa: E402
from hcp.web import App, HttpError, Response, load_config, new_token, resolve_path, resolve_secret, serve  # noqa: E402

from relay.core import RelayCore, RelayError  # noqa: E402

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")


def build_app(cfg: dict) -> tuple[App, RelayCore]:
    data_dir = resolve_path(cfg, cfg["data_dir"])
    os.makedirs(data_dir, exist_ok=True)
    name = cfg.get("instance_name", "HCP Relay")

    def target_secret(tcfg: dict, key: str):
        merged = dict(tcfg, _config_dir=cfg["_config_dir"])
        return resolve_secret(merged, key)

    core = RelayCore(cfg, data_dir, lambda v: resolve_path(cfg, v), target_secret, name)
    token = resolve_secret(cfg, "auth_token")
    if not token and not cfg.get("allow_no_auth"):
        raise SystemExit("relay config: auth_token (or auth_token_env / auth_token_file) is required")
    log = resolve_path(cfg, cfg["access_log"]) if cfg.get("access_log") else os.path.join(data_dir, "access.log")
    app = App("Relay", resolve_path(cfg, cfg["web_dir"]) if cfg.get("web_dir") else WEB_DIR, token, log)
    max_upload = int(float(cfg.get("max_upload_mb", 512)) * 1024 * 1024)

    def guard(fn):
        def inner(req):
            try:
                return fn(req)
            except RelayError as exc:
                raise HttpError(exc.status, exc.code, exc.message)
        return inner

    @app.route("GET", "/api/relay/health", auth=False)
    def health(req):
        return {"ok": True, "status": "up", "instance": name, "implementation": f"hcp-relay/{__version__}"}

    @app.route("GET", "/api/relay/info")
    def info(req):
        return {"ok": True, "instance": name, "implementation": f"hcp-relay/{__version__}",
                "protocol": {"version": PROTOCOL_VERSION, "supported_versions": list(SUPPORTED_PROTOCOL_VERSIONS)},
                "max_upload_bytes": max_upload, "path_relay": core.path_config(), "targets": core.public_targets(),
                "allowed_target_hosts": sorted(core.allowed_hosts)}

    @app.route("GET", "/api/relay/targets")
    def targets(req):
        return {"ok": True, "targets": core.public_targets()}

    @app.route("POST", "/api/relay/targets")
    @guard
    def add_target(req):
        b = req.json()
        return Response(201, {"ok": True, "target": core.save_target(b.get("name", ""), b.get("url", ""), b.get("token"))})

    @app.route("POST", "/api/relay/targets/{name}/check")
    @guard
    def check_target(req):
        return {"ok": True, "check": core.check_target(req.params["name"])}

    @app.route("GET", "/api/relay/targets/{name}/deployments")
    @guard
    def target_deployments(req):
        try:
            return {"ok": True, **core.connector(req.params["name"]).deployments(int(req.arg("limit", "20")))}
        except Exception as exc:  # ConnectorError
            raise HttpError(502, getattr(exc, "code", "E_TARGET_ERROR"), getattr(exc, "message", str(exc)))

    @app.route("POST", "/api/relay/manual/upload")
    @guard
    def manual_upload(req):
        fd, tmp = tempfile.mkstemp(dir=os.path.join(core.data, "staged"), suffix=".part")
        os.close(fd)
        try:
            req.body_stream_to(tmp, max_upload)
            rec = core.stage_upload(tmp, unquote(req.headers.get("X-HCP-File-Name", "package.hcp")), req.headers.get("X-HCP-Package-SHA256"))
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        return Response(201, {"ok": True, "staged": rec})

    @app.route("GET", "/api/relay/path/config")
    def path_config(req):
        return {"ok": True, **core.path_config()}

    @app.route("POST", "/api/relay/path/check")
    @guard
    def path_check(req):
        return {"ok": True, "check": core.check_path(req.json().get("path", ""))}

    @app.route("POST", "/api/relay/path/list")
    @guard
    def path_list(req):
        return {"ok": True, **core.list_path(req.json().get("path", ""))}

    @app.route("POST", "/api/relay/path/stage")
    @guard
    def path_stage(req):
        b = req.json()
        return Response(201, {"ok": True, "staged": core.stage_from_path(b.get("path", ""), b.get("file", ""))})

    @app.route("GET", "/api/relay/staged")
    def staged_list(req):
        return {"ok": True, "staged": core.list_staged()}

    @app.route("GET", "/api/relay/staged/{sid}")
    @guard
    def staged_one(req):
        return {"ok": True, "staged": core.staged(req.params["sid"])}

    @app.route("POST", "/api/relay/jobs")
    @guard
    def start_job(req):
        b = req.json()
        job = core.start_job(b.get("staged_id", ""), b.get("target", ""), b.get("action", "auto"), b.get("mode", "deliver"),
                             str(b.get("requested_by") or "supervisor")[:64], wait=bool(b.get("wait")))
        return Response(202 if job["status"] in ("queued", "running") else 200, {"ok": True, "job": job})

    @app.route("GET", "/api/relay/jobs")
    def jobs(req):
        return {"ok": True, "jobs": core.list_jobs(int(req.arg("limit", "50")))}

    @app.route("GET", "/api/relay/jobs/{jid}")
    @guard
    def job(req):
        return {"ok": True, "job": core.job(req.params["jid"])}

    return app, core


def init_config(a) -> int:
    if os.path.exists(a.out) and not a.force:
        print(f"{a.out} exists (use --force)", file=sys.stderr)
        return 2
    token_file = os.path.join(os.path.dirname(os.path.abspath(a.out)), a.token_file)
    with open(token_file, "w", encoding="utf-8") as fh:
        fh.write(new_token() + "\n")
    os.chmod(token_file, 0o600)
    cfg = {"instance_name": a.name, "host": a.host, "port": a.port, "data_dir": a.data_dir, "auth_token_file": a.token_file,
           "max_upload_mb": 512, "client_timeout_s": 120, "allowed_target_hosts": [],
           "targets": [], "path_relay": {"sources": [], "allowed_roots": []}}
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)
    print(f"wrote {a.out} and {token_file}; add targets and path_relay sources before use")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="hcp-relay", description="HCP Relay server")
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
    i.add_argument("--name", default="HCP Relay")
    i.add_argument("--token-file", dest="token_file", default="relay.token")
    i.add_argument("--force", action="store_true")
    a = p.parse_args(argv)
    if a.cmd == "init-config":
        return init_config(a)
    if a.cmd != "run":
        p.print_help()
        return 2
    cfg = load_config(a.config, ("host", "port", "data_dir"))
    app, _ = build_app(cfg)
    serve(app, a.host or cfg["host"], a.port if a.port is not None else int(cfg["port"]), f"HCP Relay ({cfg.get('instance_name', '')})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
