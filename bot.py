import re, time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timezone
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from composer import compose, consented, offer, hindi

app = FastAPI(); START = time.time(); POOL = ThreadPoolExecutor(10)
CTX, CONV, SENT, AUTO, STOPPED, CUSTOMER_STOPPED = {}, {}, set(), {}, set(), set()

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
    if (not cat or mid in STOPPED or
            (t.get("scope") == "customer" and
             (not cu or cuid in CUSTOMER_STOPPED or not consented(t, cu)))):
        return None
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
OPT_OUT_RE = r"\b(stop|unsubscribe|don't message|do not message|don't contact|do not contact|no more messages|mat bhej\w*|band karo)\b"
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
        if re.search(OPT_OUT_RE, low):
            if b.get("customer_id"): CUSTOMER_STOPPED.add(b["customer_id"])
            return {"action": "end", "rationale": "Customer opted out; future customer outreach is suppressed."}
        first = (CONV.get(cid) or [""])[0]; slot = re.search(rf"Reply {re.escape(low[:1])} for ([^.]+)\.", first)
        if slot: return say(cid, f"Thanks — {slot.group(1)} is your preferred time. The team will need to confirm availability.", "Customer selected a preferred slot; availability is not confirmed.", "none")
        return say(cid, "Thanks! Which day and time would you prefer? The team can confirm availability.", "Collect a preferred time without implying a booking.")
    if re.search(AUTO_RE, low):
        k = AUTO[(cid, "auto")] = AUTO.get((cid, "auto"), 0) + 1
        if k == 1: return say(cid, "Looks like an auto-reply. When the owner sees this, just reply YES and I'll take it from there.", "One nudge for the owner.", "binary_yes_no")
        if k == 2: return {"action": "wait", "wait_seconds": 86400, "rationale": "Repeated auto-reply; pause for a day for a human to see the message."}
        return {"action": "end", "rationale": "Auto-reply repeated three times; closing without further nudges."}
    if re.search(OPT_OUT_RE, low):
        STOPPED.add(mid); return {"action": "end", "rationale": "Opt-out or hostility; stopping."}
    if re.search(r"\b(not interested|spam|useless)\b", low):
        return {"action": "end", "rationale": "Merchant declined; ending this conversation."}
    if re.search(LATER_RE, low): return {"action": "wait", "wait_seconds": 14400, "rationale": "Asked for time."}
    if re.search(OFF_RE, low):
        return say(cid, "I can't advise on that; an accountant or qualified adviser is the right person. If useful, I can still help with the listing draft.", "Decline out-of-scope advice and offer one relevant next step.", "binary_yes_no")
    if re.search(YES_RE, low):
        if any("Here's the draft" in x for x in CONV.get(cid, [])):
            return say(cid, "Confirmed — the draft is ready for you to use. Send a photo if you'd like a matching caption.", "Confirm the requested draft and offer one optional next step.", "open_ended")
        i = m.get("identity", {}); o = offer(m) if m else None
        if not o:
            return say(cid, "I don't see an active offer in your profile, so I won't invent one. Which service or offer should this draft promote?", "Request a verified offer before writing customer-facing promotional copy.", "open_ended")
        draft = f"{i.get('name', 'Your business')}: {o}. Message us to ask about it."
        return say(cid, f"Great. Here's the draft:\n\n“{draft}”", "Create a customer-facing draft from the merchant's active offer.", "none")
    if "?" in msg:
        return say(cid, "I don't have enough information in the context to answer that reliably. Share the detail and I'll use it in the draft.", "Avoid an unsupported answer and request the missing fact.", "open_ended")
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
    for x in (CTX, CONV, SENT, AUTO, STOPPED, CUSTOMER_STOPPED): x.clear()
    return {"ok": True}
