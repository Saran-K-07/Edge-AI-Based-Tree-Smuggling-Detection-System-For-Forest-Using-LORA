"""Minimal LAN dashboard for the edge node.

Served by Flask on the Pi. It shows recent events, node heartbeat status, and
the snapshot attached to each detection so a ranger can review evidence.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path

from flask import Flask, abort, jsonify, render_template_string, send_file

from .config import resolve
from .events import EventStore

_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="15">
<title>Forest Guard - Edge AI</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin: 0; font: 14px/1.45 -apple-system, Segoe UI, Roboto, sans-serif;
         background: #0d1117; color: #e6edf3; }
  header { padding: 16px 24px; border-bottom: 1px solid #21262d;
           display: flex; gap: 24px; align-items: baseline; flex-wrap: wrap; }
  h1 { font-size: 18px; margin: 0; letter-spacing: .3px; }
  .muted { color: #8b949e; }
  main { padding: 20px 24px; display: grid; gap: 20px; }
  .cards { display: flex; gap: 12px; flex-wrap: wrap; }
  .card { background: #161b22; border: 1px solid #21262d; border-radius: 10px;
          padding: 12px 16px; min-width: 130px; }
  .card .n { font-size: 24px; font-weight: 600; }
  table { width: 100%; border-collapse: collapse; background: #161b22;
          border: 1px solid #21262d; border-radius: 10px; overflow: hidden; }
  th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid #21262d;
           white-space: nowrap; }
  th { color: #8b949e; font-weight: 500; font-size: 12px; text-transform: uppercase; }
  tr:last-child td { border-bottom: 0; }
  .tag { padding: 2px 8px; border-radius: 999px; font-size: 12px; }
  .detection { background: #3d1418; color: #ff7b72; }
  .suspect { background: #3d2f10; color: #d29922; }
  .vibration { background: #1f2d3d; color: #58a6ff; }
  .heartbeat { background: #12261a; color: #3fb950; }
  .system { background: #2d2438; color: #bc8cff; }
  img.thumb { height: 48px; border-radius: 6px; display: block; }
  a { color: #58a6ff; text-decoration: none; }
  .wrap { overflow-x: auto; }
</style>
</head>
<body>
<header>
  <h1>Forest Guard</h1>
  <span class="muted">Edge AI tree-smuggling detection &middot; auto-refresh 15 s</span>
</header>
<main>
  <div class="cards">
    {% for kind, n in counts.items() %}
    <div class="card"><div class="n">{{ n }}</div><div class="muted">{{ kind }} today</div></div>
    {% endfor %}
    <div class="card"><div class="n">{{ events|length }}</div><div class="muted">recent events</div></div>
  </div>

  <div class="wrap">
  <table>
    <thead><tr><th>Time (local)</th><th>Node</th><th>Kind</th><th>Label</th>
      <th>Conf</th><th>Battery</th><th>RSSI</th><th>Link</th><th>Snapshot</th></tr></thead>
    <tbody>
    {% for e in events %}
    <tr>
      <td>{{ e.local_time }}</td>
      <td>{{ e.node_id or '-' }}</td>
      <td><span class="tag {{ e.kind }}">{{ e.kind }}</span></td>
      <td>{{ e.label or '-' }}</td>
      <td>{% if e.score is not none %}{{ '%.0f'|format(e.score * 100) }}%{% else %}-{% endif %}</td>
      <td>{% if e.battery_v is not none %}{{ '%.2f'|format(e.battery_v) }} V{% else %}-{% endif %}</td>
      <td>{% if e.rssi is not none %}{{ '%.0f'|format(e.rssi) }} dBm{% else %}-{% endif %}</td>
      <td>{{ e.delivery }}</td>
      <td>{% if e.image_path %}<a href="/events/{{ e.id }}/image" target="_blank">
          <img class="thumb" src="/events/{{ e.id }}/image" alt="snapshot"></a>{% else %}-{% endif %}</td>
    </tr>
    {% else %}
    <tr><td colspan="9" class="muted">No events yet.</td></tr>
    {% endfor %}
    </tbody>
  </table>
  </div>

  <div class="wrap">
  <table>
    <thead><tr><th>Node</th><th>Status</th><th>Last heartbeat</th><th>Battery</th><th>RSSI</th></tr></thead>
    <tbody>
    {% for n in nodes %}
    <tr>
      <td>{{ n.node_id }}</td>
      <td><span class="tag {{ 'heartbeat' if n.online else 'detection' }}">
        {{ 'online' if n.online else 'stale' }}</span></td>
      <td>{{ n.last_seen }}</td>
      <td>{% if n.battery_v is not none %}{{ '%.2f'|format(n.battery_v) }} V{% else %}-{% endif %}</td>
      <td>{% if n.rssi is not none %}{{ '%.0f'|format(n.rssi) }} dBm{% else %}-{% endif %}</td>
    </tr>
    {% else %}
    <tr><td colspan="5" class="muted">No heartbeats received.</td></tr>
    {% endfor %}
    </tbody>
  </table>
  </div>
</main>
</body>
</html>"""


def create_app(store: EventStore, snapshot_dir: str | Path) -> Flask:
    app = Flask(__name__)
    snapshots = Path(snapshot_dir).resolve()

    @app.route("/")
    def index():
        events = store.recent(60)
        for event in events:
            ts = event.get("ts")
            event["local_time"] = (
                datetime.fromtimestamp(ts).strftime("%d %b %H:%M:%S") if ts else "-"
            )
            event["delivery"] = "-"
            if event.get("meta"):
                try:
                    event["delivery"] = json.loads(event["meta"]).get(
                        "delivery", "-"
                    )
                except ValueError:
                    pass
        return render_template_string(
            _PAGE,
            events=events,
            counts=store.today_counts(),
            nodes=store.node_status(),
        )

    @app.route("/api/events")
    def api_events():
        return jsonify(store.recent(100))

    @app.route("/api/status")
    def api_status():
        return jsonify({"counts": store.today_counts(), "nodes": store.node_status()})

    @app.route("/events/<int:event_id>/image")
    def event_image(event_id: int):
        event = store.get(event_id)
        if not event or not event.get("image_path"):
            abort(404)
        path = Path(event["image_path"]).resolve()
        if snapshots not in path.parents and path != snapshots:
            abort(403)
        if not path.exists():
            abort(404)
        return send_file(path, mimetype="image/jpeg")

    @app.route("/health")
    def health():
        return {"ok": True}

    return app


def start_dashboard(cfg, store: EventStore) -> threading.Thread:
    app = create_app(store, resolve(cfg.storage.snapshot_dir))
    thread = threading.Thread(
        target=lambda: app.run(
            host=cfg.dashboard.host,
            port=int(cfg.dashboard.port),
            threaded=True,
            use_reloader=False,
        ),
        name="dashboard",
        daemon=True,
    )
    thread.start()
    return thread
