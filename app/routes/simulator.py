"""Local WhatsApp simulator: fake inbound messages, zero Meta messages.

Disabled automatically when WHATSAPP_MODE=live (a simulated message would
trigger real, budget-consuming replies).
"""
from __future__ import annotations

import json

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from app import db
from app.config import settings
from app.routes.webhook import sign
from app.utils import is_valid_phone
from app.whatsapp.sim_payloads import inbound_message
from app.whatsapp.templates import interactive_view

router = APIRouter(prefix="/simulator")


class SimSend(BaseModel):
    phone: str
    text: str | None = None
    type: str = "text"
    name: str = "Simulated Patient"
    reply_id: str = ""          # type "interactive": the id of the tapped button / list row
    reply_kind: str = "button"  # button | list


def _guard() -> None:
    if not settings.simulator_enabled:
        raise HTTPException(403, "simulator disabled (WHATSAPP_MODE=live or SIMULATOR_ENABLED=false)")


def _outbox_rows(phone: str, after_id: int) -> list[dict]:
    return [_row(r) for r in db.col("outbox").find({"phone": phone, "_id": {"$gt": after_id}}).sort("_id", 1)]


def _row(r: dict) -> dict:
    return {"id": r["_id"], "kind": r["kind"], "status": r["status"], "mode": r.get("mode"), "text": r.get("text", ""),
            "media_url": f"/simulator/media/{r['_id']}" if r["kind"] == "document" and r.get("pdf_report_id") else None,
            "filename": ((r.get("payload") or {}).get("document") or {}).get("filename"),
            "ui": interactive_view(r.get("payload")), "at": r["created_at"].isoformat()}


async def post_to_webhook(app, payload: dict) -> int:  # noqa: ANN001
    body = json.dumps(payload).encode()
    headers = {"content-type": "application/json"}
    if settings.whatsapp_app_secret:
        headers["x-hub-signature-256"] = sign(body, settings.whatsapp_app_secret)
    # In-process ASGI call; the turn itself runs on the queue (see sim_send).
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://sim") as c:
        r = await c.post("/webhook", content=body, headers=headers)
    return r.status_code


@router.post("/send")
async def sim_send(req: SimSend, request: Request):
    _guard()
    if not is_valid_phone(req.phone):
        raise HTTPException(422, "invalid phone")
    top = db.col("outbox").find_one({}, {"_id": 1}, sort=[("_id", -1)])
    last = top["_id"] if top else 0
    payload = inbound_message(req.phone, req.text, req.type, req.name, reply_id=req.reply_id,
                              reply_kind=req.reply_kind)
    code = await post_to_webhook(request.app, payload)
    if code != 200:
        raise HTTPException(502, f"webhook returned {code}")
    from app.infra.queue import get_queue
    await get_queue().drain(req.phone)  # the simulator shows the reply, so wait for the turn
    out = _outbox_rows(req.phone, last)
    replies = [o["text"] for o in out if o["kind"] in ("text", "interactive")]
    return {"webhook_status": code, "message_id": payload["entry"][0]["changes"][0]["value"]["messages"][0]["id"],
            "reply": "\n\n".join(replies), "outbox": out}


@router.get("/messages")
def sim_messages(phone: str):
    _guard()
    ins = db.col("messages").find({"phone": phone, "direction": "in"}).sort("_id", 1)
    outs = db.col("outbox").find({"phone": phone, "status": {"$ne": "superseded"}}).sort("_id", 1)
    items = [{"dir": "in", "text": m.get("text", ""), "type": m.get("msg_type"), "at": m["created_at"].isoformat()}
             for m in ins]
    items += [{"dir": "out", **_row(o)} for o in outs]
    items.sort(key=lambda x: (x["at"], 0 if x["dir"] == "in" else 1))
    return items


@router.get("/media/{outbox_id}")
def sim_media(outbox_id: int):
    _guard()
    r = db.col("outbox").find_one({"_id": outbox_id}, {"pdf_report_id": 1, "payload": 1})
    pdf = db.load_pdf((r or {}).get("pdf_report_id"))
    if not pdf:
        raise HTTPException(404, "no media")
    name = (((r or {}).get("payload") or {}).get("document") or {}).get("filename") or "Report.pdf"
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"'})


SIM_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>WhatsApp Simulator</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
*{box-sizing:border-box}body{margin:0;font-family:system-ui,sans-serif;background:#d1d7db;display:flex;justify-content:center}
.app{width:420px;max-width:100%;height:100vh;display:flex;flex-direction:column;background:#efeae2}
.top{background:#075e54;color:#fff;padding:10px 12px;display:flex;gap:8px;align-items:center}
.top input{flex:1;padding:6px;border-radius:4px;border:0}.top button{padding:6px 10px;border:0;border-radius:4px}
#chat{flex:1;overflow-y:auto;padding:10px}
.b{max-width:80%;margin:6px 0;padding:7px 10px;border-radius:8px;white-space:pre-wrap;font-size:14.5px;
 box-shadow:0 1px 1px #0002;line-height:1.35}
.in{background:#d9fdd3;margin-left:auto}.out{background:#fff}
.meta{font-size:11px;color:#667781;text-align:right;margin-top:3px}
.doc{display:flex;gap:10px;align-items:center;background:#f5f6f6;border-radius:6px;padding:8px;margin-bottom:5px}
.doc .ic{background:#e53935;color:#fff;font-weight:700;font-size:11px;padding:8px 5px;border-radius:3px}
.tpl{border-left:3px solid #25d366}
.bar{display:flex;gap:6px;padding:8px;background:#f0f2f5}
.bar input{flex:1;padding:10px;border-radius:20px;border:0;font-size:15px}
.bar button{border:0;background:#00a884;color:#fff;border-radius:50%;width:42px;height:42px;font-size:18px;cursor:pointer}
.bar .att{background:#8696a0}
</style></head><body><div class="app">
<div class="top"><b>📱</b><input id="phone" value="919900000001" list="phones">
<datalist id="phones"></datalist><button onclick="load()">Open</button></div>
<div id="chat"></div>
<div class="bar"><button class="att" title="send a fake image" onclick="send('image')">📎</button>
<input id="msg" placeholder="Type a message" onkeydown="if(event.key==='Enter')send()">
<button onclick="send()">➤</button></div></div>
<script>
const chat=document.getElementById('chat');
for(let i=1;i<=20;i++){const o=document.createElement('option');o.value='9199000000'+String(i).padStart(2,'0');phones.appendChild(o);}
function bubble(m){const d=document.createElement('div');d.className='b '+(m.dir==='in'?'in':'out');
 if(m.kind==='document'){const c=document.createElement('div');c.className='doc';
  c.innerHTML='<span class=ic>PDF</span>';const a=document.createElement('a');
  a.textContent=m.filename||'Report.pdf';if(m.media_url){a.href=m.media_url;a.target='_blank';}
  c.appendChild(a);d.appendChild(c);if(m.status==='pending'){const p=document.createElement('i');
  p.textContent='(pending – will be sent when the patient replies)';c.appendChild(p);}}
 if(m.kind==='template'){d.classList.add('tpl');}
 const t=document.createElement('div');
 t.textContent=m.dir==='in'?(m.type==='text'?m.text:'📷 '+m.type):(m.kind==='template'?'📋 Template message: '+m.text:m.text);
 d.appendChild(t);const meta=document.createElement('div');meta.className='meta';
 meta.textContent=(m.at||'').slice(11,16)+(m.dir==='out'?' · '+m.status+' ('+m.mode+')':'');d.appendChild(meta);
 chat.appendChild(d);chat.scrollTop=chat.scrollHeight;}
async function load(){chat.innerHTML='';const r=await fetch('/simulator/messages?phone='+phone.value);
 (await r.json()).forEach(bubble);}
async function send(type){type=type||'text';const text=msg.value.trim();if(type==='text'&&!text)return;
 msg.value='';bubble({dir:'in',text,type,at:new Date().toISOString()});
 const typing=document.createElement('div');typing.className='b out';typing.textContent='typing…';chat.appendChild(typing);
 const r=await fetch('/simulator/send',{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({phone:phone.value,text,type})});typing.remove();
 if(!r.ok){bubble({dir:'out',text:'⚠️ '+r.status+' '+await r.text(),kind:'text',status:'error',mode:''});return;}
 (await r.json()).outbox.forEach(o=>bubble({dir:'out',...o}));}
load();
</script></body></html>"""


@router.get("", response_class=HTMLResponse)
def sim_page():
    _guard()
    return SIM_HTML
