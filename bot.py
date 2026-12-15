import re, time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timezone
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from composer import compose, consented, offer, hindi

app = FastAPI(); START = time.time(); POOL = ThreadPoolExecutor(10)
CTX, CONV, SENT, AUTO, STOPPED = {}, {}, set(), {}, set()

def get(scope, cid): return CTX.get((scope, cid), {}).get("payload")
def err(code, **kw): return JSONResponse({"accepted": False, **kw}, status_code=code)

@app.post("/v1/context")
async def context(r: Request):
    try:
        b = await r.json(); scope, cid, ver, payload = b["scope"], b["context_id"], int(b["version"]), b["payload"]
    except Exception as e:
        return err(400, reason="malformed", details=str(e))
    if scope not in ("category", "merchant", "customer", "trigger"): return err(400, reason="invalid_scope")
    cur = CTX.get((scope, cid))
    if cur and cur["version"] > ver: return err(409, reason="stale_version", current_version=cur["version"])
    if not cur or ver > cur["version"]: CTX[(scope, cid)] = {"version": ver, "payload": payload}
    return {"accepted": True, "ack_id": f"ack_{cid}_v{ver}", "stored_at": datetime.now(timezone.utc).isoformat()}

def build(tid):
    t = get("trigger", tid)
    if not t: return None
    mid = t.get("merchant_id") or t.get("payload", {}).get("merchant_id")
    cuid = t.get("customer_id"); m = get("merchant", mid)
    cat = m and get("category", m.get("category_slug"))
    cu = get("customer", cuid) if cuid else None
    if not cat or mid in STOPPED or (t.get("scope") == "customer" and not (cu and consented(t, cu))): return None
    a = compose(cat, m, t, cu)
    return {**a, "conversation_id": f"conv_{mid}_{tid}", "merchant_id": mid, "customer_id": cuid, "trigger_id": tid,
            "template_name": f"vera_{t.get('kind','generic')}_v1", "template_params": [a["body"]]}

@app.post("/v1/tick")
def tick(b: dict):
    ids = sorted(b.get("available_triggers", []), key=lambda i: -(get("trigger", i) or {}).get("urgency", 0))
    futures = [POOL.submit(build, i) for i in ids[:40]]
    done, _ = wait(futures, timeout=10)
    actions, seen = [], set()
    for f in futures:  # urgency order
        if f not in done or f.exception() or not f.result(): continue
        a = f.result(); who_ = (a["merchant_id"], a["customer_id"])
        if a["suppression_key"] in SENT or who_ in seen: continue
        SENT.add(a["suppression_key"]); seen.add(who_); actions.append(a)
        CONV[a["conversation_id"]] = [a["body"]]
        if len(actions) == 20: break
    return {"actions": actions}

AUTO_RE = r"thank you for contacting|thanks for contacting|will (respond|get back)|automated (assistant|reply|message)|jaankari ke liye|team tak"
STOP_RE = r"\b(stop|unsubscribe|not interested|spam|useless|mat bhej\w*|band karo)\b"
YES_RE = r"\b(yes|yeah|ok|okay|sure|let'?s do|go ahead|do it|send|haan|chalega|karo|kar do|join|judrna|confirm)\b"
LATER_RE = r"\b(later|busy|tomorrow|baad mein|kal)\b"
OFF_RE = r"\b(gst|tax|loan|itr|salary|legal|visa)\b"

def say(cid, body, why, cta="open_ended"):
    hist = CONV.setdefault(cid, [])
    if body in hist: return {"action": "end", "rationale": "Would repeat myself; closing."}
    hist.append(body)
    return {"action": "send", "body": body, "cta": cta, "rationale": why}

@app.post("/v1/reply")
def reply(b: dict):
    cid, mid, msg = b.get("conversation_id", ""), b.get("merchant_id"), str(b.get("message", "")).strip()
    low = msg.lower(); m = get("merchant", mid) or {}; hi = hindi(m) if m else False
    if b.get("from_role") == "customer":
        if re.search(STOP_RE, low): return {"action": "end", "rationale": "Customer opted out."}
        first = (CONV.get(cid) or [""])[0]; slot = re.search(rf"Reply {re.escape(low[:1])} for ([^.]+)\.", first)
        if slot: return say(cid, f"Noted: {slot.group(1)}. The team will confirm your booking shortly.", "Customer picked a slot.", "none")
        return say(cid, "Thanks! Which day and time suit you best?", "Collect a preferred time.")
    n = AUTO[(mid, low)] = AUTO.get((mid, low), 0) + 1
    if re.search(AUTO_RE, low) or (n >= 3 and len(low) > 25):
        k = AUTO[(mid, "auto")] = AUTO.get((mid, "auto"), 0) + 1
        if k == 1: return say(cid, "Looks like an auto-reply. When the owner sees this, just reply YES and I'll take it from there.", "One nudge for the owner.", "binary_yes_no")
        return {"action": "end", "rationale": "Repeated auto-reply; no human on the line."}
    if re.search(STOP_RE, low):
        STOPPED.add(mid); return {"action": "end", "rationale": "Opt-out or hostility; stopping."}
    if re.search(LATER_RE, low): return {"action": "wait", "wait_seconds": 14400, "rationale": "Asked for time."}
    if re.search(OFF_RE, low):
        return say(cid, "That one is outside what I can help with; your accountant or adviser is the right person. On your listing: reply YES and I'll prepare the draft.", "Decline off-topic, return to task.", "binary_yes_no")
    if re.search(YES_RE, low):
        if any("Here's the draft" in x for x in CONV.get(cid, [])):
            return say(cid, "Confirmed. I'm taking this draft forward; next, send me one photo to go with it.", "Move to execution.", "none")
        i = m.get("identity", {}); o = offer(m) if m else None
        draft = f"{i.get('name','Our business')}, {i.get('locality','near you')}: {o or 'now taking bookings'}. Message us to book."
        return say(cid, f"Great. Here's the draft:\n\n“{draft}”\n\nReply CONFIRM to proceed, or send your changes.", "Commitment received; act without re-qualifying.", "binary_confirm")
    if "?" in msg:
        return say(cid, "Good question. I only want to tell you what your data shows, so I'll check that before answering. Meanwhile, reply YES to see the draft.", "No grounded answer available.", "binary_yes_no")
    offer_ = offer(m) if m else None
    return say(cid, f"Noted, I'll build it around that{' with ' + offer_ if offer_ else ''}. Reply YES to see the draft.", "Use merchant input.", "binary_yes_no")

@app.get("/v1/healthz")
def healthz():
    n = {s: 0 for s in ("category", "merchant", "customer", "trigger")}
    for s, _ in CTX: n[s] += 1
    return {"status": "ok", "uptime_seconds": int(time.time() - START), "contexts_loaded": n}

@app.get("/v1/metadata")
def metadata():
    return {"team_name": "Tejas", "team_members": ["Tejas"], "model": "rules + optional LLM rewrite",
            "approach": "deterministic signal selection, grounded templates, validated LLM polish", "version": "1.0.0"}

@app.post("/v1/teardown")
def teardown():
    for x in (CTX, CONV, SENT, AUTO, STOPPED): x.clear()
    return {"ok": True}
