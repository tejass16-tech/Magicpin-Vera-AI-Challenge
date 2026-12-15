"""Code picks the signal and facts; an optional LLM only rewords them."""
import json, os, re, urllib.request

def pct(x):
    try:
        return f"{abs(round(float(x)*100))}%"
    except (TypeError, ValueError):
        return ""

def as_dict(value):
    return value if isinstance(value, dict) else {}

def nice(s): return str(s).replace("_", " ")

def who(m):
    m = as_dict(m)
    i = as_dict(m.get("identity")); n = i.get("owner_first_name")
    if not n: return i.get("name", "there")
    return f"Dr. {n.removeprefix('Dr. ')}" if m.get("category_slug") == "dentists" else n

def offer(m):
    m = as_dict(m)
    return next((o.get("title") for o in (m.get("offers") or [])
                 if isinstance(o, dict) and o.get("status") == "active" and o.get("title")), None)


CUSTOMER_TRIGGER_SCOPES = {
    "recall_due": {"recall_reminders"},
    "appointment_tomorrow": {"appointment_reminders"},
    "chronic_refill_due": {"refill_reminders", "recall_alerts"},
    "wedding_package_followup": {"bridal_package_followup"},
    "trial_followup": {"kids_program_updates"},
    "customer_lapsed_hard": {"winback_offers"},
}


def has_consent(customer, scope):
    scopes = as_dict(as_dict(customer).get("consent")).get("scope", [])
    return scope in scopes if isinstance(scopes, (list, tuple, set)) else False

def hindi(m, c=None):
    m, c = as_dict(m), as_dict(c)
    if c: return str(as_dict(c.get("identity")).get("language_pref", "")).lower().startswith("hi")
    languages = as_dict(m.get("identity")).get("languages", [])
    return isinstance(languages, (list, tuple, set)) and "hi" in languages

def digest(cat, p, kind=None):
    cat, p = as_dict(cat), as_dict(p)
    items = [item for item in (cat.get("digest") or []) if isinstance(item, dict)]
    ref = p.get("top_item_id") or p.get("digest_item_id") or p.get("alert_id")
    if isinstance(p.get("top_item"), dict): return p["top_item"]
    return next((d for d in items if d.get("id") == ref), None) or next((d for d in items if d.get("kind") == kind), None)

def best_signal(cat, m):
    """For empty or unknown triggers: the strongest TRUE thing about this merchant."""
    cat, m = as_dict(cat), as_dict(m)
    perf, peer = as_dict(m.get("performance")), as_dict(as_dict(cat).get("peer_stats"))
    d, agg = as_dict(perf.get("delta_7d")), as_dict(m.get("customer_aggregate"))
    loc = as_dict(m.get("identity")).get("locality") or "your area"
    if isinstance(d.get("calls_pct"), (int, float)) and d["calls_pct"] <= -0.1:
        return f"your calls are down {pct(d['calls_pct'])} over the last 7 days (your dashboard)", "a Google post to win them back"
    ctr, pc = perf.get("ctr"), peer.get("avg_ctr")
    if isinstance(ctr, (int, float)) and isinstance(pc, (int, float)) and ctr < pc and perf.get("views") is not None:
        return f"your listing got {perf.get('views')} views in {perf.get('window_days',30)} days, but CTR is {ctr*100:.1f}% against a {pc*100:.1f}% category average", "a sharper Google post to lift it"
    if agg.get("lapsed_180d_plus"):
        return f"{agg['lapsed_180d_plus']} of your customers haven't visited in 180+ days (your records)", "a short win-back WhatsApp for them"
    if isinstance(d.get("views_pct"), (int, float)) and d["views_pct"] >= 0.1:
        return f"your views are up {pct(d['views_pct'])} over 7 days", "a post to turn that attention into calls"
    if perf.get("views") is not None and perf.get("calls") is not None:
        return f"your listing in {loc} got {perf.get('views')} views and {perf.get('calls')} calls in {perf.get('window_days',30)} days", "a fresh Google post to get more calls"
    return f"your listing in {loc} could use a fresh update", "a Google post based on your current offer"

def merchant_msg(cat, m, t):
    """Returns (why_now_with_fact, thing_we_will_draft)."""
    cat, m, t = as_dict(cat), as_dict(m), as_dict(t)
    k, p, o = t.get("kind", ""), as_dict(t.get("payload")), offer(m)
    perf, agg = as_dict(m.get("performance")), as_dict(m.get("customer_aggregate"))
    d = digest(cat, p, {"research_digest": "research", "regulation_change": "compliance", "cde_opportunity": "cde"}.get(k))
    if k in ("research_digest", "regulation_change", "cde_opportunity", "supply_alert") and d:
        title = d.get("title") or d.get("summary")
        if not title:
            return best_signal(cat, m)
        fact = f"{title} ({d.get('source','category digest')})"
        if d.get("trial_n"): fact += f", {d['trial_n']}-patient study"
        if p.get("deadline_iso"): fact += f"; deadline {p['deadline_iso']}"
        if p.get("affected_batches"): fact += f"; {p.get('molecule')} batches {', '.join(p['affected_batches'])} from {p.get('manufacturer')}"
        if k == "research_digest" and agg.get("high_risk_adult_count"):
            fact += f". Relevant to your {agg['high_risk_adult_count']} high-risk adult patients"
        return fact, {"supply_alert": "the customer notice and a shelf checklist", "regulation_change": "a compliance checklist"}.get(k, "a 3-line summary you can use")
    if p.get("placeholder"): return best_signal(cat, m)
    if k in ("perf_dip", "seasonal_perf_dip"):
        raw_delta = p.get("delta_pct")
        metric, delta = p.get("metric"), pct(raw_delta)
        if not metric or not delta or not isinstance(raw_delta, (int, float)) or raw_delta >= 0: return best_signal(cat, m)
        window = str(p.get("window") or "7d").replace("7d", "the last 7 days")
        f = f"your {nice(metric)} are down {delta} in {window}"
        if p.get("is_expected_seasonal"):
            return f + f". This looks seasonal ({nice(p.get('season_note',''))}), so I'd hold ad spend and focus on existing members", "a retention message for them"
        return f, "a recovery post" + (f" around {o}" if o else "")
    if k == "perf_spike":
        raw_delta = p.get("delta_pct")
        metric, delta = p.get("metric"), pct(raw_delta)
        if not metric or not delta or not isinstance(raw_delta, (int, float)) or raw_delta <= 0: return best_signal(cat, m)
        window = str(p.get("window") or "7d").replace("7d", "the last 7 days")
        return f"your {nice(metric)} are up {delta} in {window}" + (f", likely from your {nice(p['likely_driver'])}" if p.get("likely_driver") else ""), "a follow-up post while it's working"
    if k == "renewal_due":
        facts = []
        if p.get("plan"): facts.append(f"your {p['plan']} plan")
        if p.get("days_remaining") is not None: facts.append(f"ends in {p['days_remaining']} days")
        if p.get("renewal_amount") is not None: facts.append(f"renews at ₹{p['renewal_amount']}")
        if perf.get("views") is not None and perf.get("calls") is not None:
            facts.append(f"last {perf.get('window_days',30)} days: {perf['views']} views and {perf['calls']} calls")
        if facts: return ", ".join(facts), "a summary of what the plan delivered"
        return best_signal(cat, m)
    if k == "competitor_opened" and p.get("competitor_name"):
        details = []
        if p.get("distance_km") is not None: details.append(f"{p['distance_km']} km away")
        if p.get("their_offer"): details.append(f"offering {p['their_offer']}")
        context = " " + " and ".join(details) if details else ""
        return f"{p['competitor_name']} opened{context}. I wouldn't start a price war" + (f"; your {o} is live" if o else ""), "a post on what makes you worth choosing"
    if k == "ipl_match_today":
        x = digest(cat, {}, "seasonal")
        if not p.get("is_weeknight") and x:
            parts = [part.strip() for part in x.get("summary", "").split(".") if part.strip()]
            caveat = parts[1] if len(parts) > 1 else (parts[0] if parts else "")
            detail = f" {caveat} ({x.get('source')})" if caveat else ""
            return f"{p.get('match')} is on today, but it's not a weeknight. I'd skip a dine-in match promo.{detail}", "a delivery post" + (f" for {o}" if o else "")
        return f"{p.get('match')} at {p.get('venue')} today", "a match-night combo post"
    if k == "review_theme_emerged":
        if p.get("theme") and p.get("occurrences_30d") is not None:
            return f"{p['occurrences_30d']} reviews in 30 days mention {nice(p['theme'])}" + (f" (“{p['common_quote']}”)" if p.get("common_quote") else ""), "a reply to those reviews"
        return best_signal(cat, m)
    if k == "milestone_reached":
        now, target = p.get("value_now"), p.get("milestone_value")
        if isinstance(now, (int, float)) and isinstance(target, (int, float)):
            return f"you're at {now} reviews, just {max(0, target-now)} short of {target}", "a review request to send recent customers"
        return best_signal(cat, m)
    if k == "curious_ask_due":
        views = perf.get("views")
        fact = f"Your listing had {views} views in {perf.get('window_days',30)} days. " if views is not None else ""
        return f"{fact}Quick one: what are customers asking for most this week?", "a post around your answer"
    if k == "active_planning_intent":
        topic = p.get("intent_topic")
        if not topic: return best_signal(cat, m)
        return f"picking up your {nice(topic)} idea" + (f", building on your {o}" if o else ""), "a one-page offer with tiers for you to edit"
    if k == "winback_eligible":
        days, lapsed, delta = p.get("days_since_expiry"), p.get("lapsed_customers_added_since_expiry"), pct(p.get("perf_dip_pct"))
        facts = []
        if days is not None: facts.append(f"{days} days since your plan expired")
        if delta: facts.append(f"performance is down {delta}")
        if lapsed is not None: facts.append(f"{lapsed} more customers have lapsed")
        if facts: return ", ".join(facts), "a win-back message for those customers"
        return best_signal(cat, m)
    if k == "gbp_unverified":
        detail = f" via {nice(p['verification_path'])}" if p.get("verification_path") else ""
        uplift = pct(p.get("estimated_uplift_pct"))
        suffix = f"; the supplied estimate is {uplift} uplift" if uplift else ""
        return f"your Google profile is still unverified{detail}{suffix}", "the step-by-step for it"
    if k == "festival_upcoming":
        festival, days = p.get("festival"), p.get("days_until")
        if not festival or not isinstance(days, (int, float)): return best_signal(cat, m)
        return f"{festival} is {days} days away" + (". Too early to discount, but right for planning" if days > 60 else ""), "a simple festive plan"
    if k == "category_seasonal":
        return f"{nice(p.get('season'))} demand shift: {', '.join(nice(x)+'%' for x in p.get('trends',[]))}", "a shelf and Google post plan"
    if k == "dormant_with_vera":
        f, a = best_signal(cat, m); return "it's been a while, so one useful thing: " + f, a
    return best_signal(cat, m)

def customer_msg(cat, m, t, c):
    cat, m, t, c = as_dict(cat), as_dict(m), as_dict(t), as_dict(c)
    k, p, o, hi = t.get("kind", ""), as_dict(t.get("payload")), offer(m), hindi(m, c)
    identity = as_dict(c.get("identity"))
    name = identity.get("name", "there").split(" (")[0].strip() or "there"
    biz = as_dict(m.get("identity")).get("name", "the team")
    rel = as_dict(c.get("relationship"))
    slots = p.get("available_slots") or p.get("next_session_options") or []
    molecules = p.get("molecule_list", [])
    molecules = molecules if isinstance(molecules, (list, tuple)) else []
    why = {"recall_due": f"your {nice(p.get('service_due','follow-up'))} is due",
           "chronic_refill_due": f"your {', '.join(str(x) for x in molecules) or 'regular medicines'} refill is due" + (f" (runs out {p['stock_runs_out_iso'][:10]})" if p.get("stock_runs_out_iso") else ""),
           "wedding_package_followup": f"{p.get('days_to_wedding','a few')} days to your wedding, a good time to start skin prep",
           "trial_followup": "hope you enjoyed your trial session",
           "appointment_tomorrow": "a reminder about your appointment tomorrow",
           "customer_lapsed_hard": (f"it's been {p['days_since_last_visit']} days since your last visit" if p.get("days_since_last_visit") is not None else "we'd be glad to welcome you back")}.get(k) or (f"it's been a while since your visit on {rel['last_visit']}" if rel.get("last_visit") else "we'd be glad to help you plan your next visit")
    body = f"Hi {name}, {biz} here. {why[0].upper()+why[1:]}."
    if o and has_consent(c, "promotional_offers"):
        body += f" Current offer: {o}."
    valid_slots = [s for s in slots if isinstance(s, dict) and s.get("label")][:2]
    if valid_slots:
        body += " " + " ".join(f"Reply {i} for {s['label']}." for i, s in enumerate(valid_slots, 1)); cta = "multi_choice_slot"
    else:
        body += " Reply YES karein, team available times share karegi." if hi else " Reply YES and the team can share available times."; cta = "binary_yes_no"
    return body, cta

def consented(t, c):
    t, c = as_dict(t), as_dict(c)
    needed = CUSTOMER_TRIGGER_SCOPES.get(t.get("kind"), set())
    # Unknown customer-trigger types default to no outreach until their consent scope is explicit.
    if not needed or c.get("preferences", {}).get("reminder_opt_in") is not True:
        return False
    scopes = as_dict(c.get("consent")).get("scope", [])
    return isinstance(scopes, (list, tuple, set)) and bool(needed.intersection(scopes))

CACHE = {}
def polish(draft, cat, hi):
    key = os.getenv("LLM_API_KEY")
    if not key: return draft
    if draft in CACHE: return CACHE[draft]
    v = cat.get("voice", {}); taboo = v.get("vocab_taboo") or v.get("taboos") or []
    system = (f"Rewrite this WhatsApp message. Tone: {v.get('tone')}. {'Natural Hindi-English mix.' if hi else 'English.'} "
              "Keep every fact, number, name and source. Add no new facts. One question, at the end. Return only the message.")
    try:
        req = urllib.request.Request(os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1") + "/chat/completions",
            data=json.dumps({"model": os.getenv("LLM_MODEL", "llama-3.3-70b-versatile"), "temperature": 0,
                             "messages": [{"role": "system", "content": system}, {"role": "user", "content": draft}]}).encode(),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "vera-bot"})
        out = json.load(urllib.request.urlopen(req, timeout=6))["choices"][0]["message"]["content"].strip().strip('"')
        nums = lambda s: set(re.findall(r"\d+(?:\.\d+)?", s.replace(",", "")))
        if nums(out) != nums(draft) or any(w.lower().split(" (")[0] in out.lower() for w in taboo) or out.count("?") > 1: out = draft
    except Exception:
        return draft
    CACHE[draft] = out
    return out

def compose(category, merchant, trigger, customer=None):
    category, merchant, trigger = as_dict(category), as_dict(merchant), as_dict(trigger)
    customer = as_dict(customer)
    trigger = dict(trigger)
    trigger["payload"] = as_dict(trigger.get("payload"))
    why = f"{nice(trigger.get('kind'))} trigger"
    if customer and consented(trigger, customer):
        body, cta = customer_msg(category, merchant, trigger, customer); send_as = "merchant_on_behalf"; hi = hindi(merchant, customer)
    else:
        fact, asset = merchant_msg(category, merchant, trigger); hi = hindi(merchant); send_as = "vera"; cta = "binary_yes_no"
        ask = f"Should I draft {asset}? " + ("Bas YES reply karein." if hi else "Reply YES.")
        body = f"{who(merchant)}, {fact}. {ask}".replace("?.", "?").replace("..", ".")
        if trigger.get("kind") == "curious_ask_due" and not trigger.get("payload", {}).get("placeholder"):
            cta = "open_ended"; body = f"{who(merchant)}, {fact}. " + ("Aap batao, main uspe post bana doongi." if hi else "Tell me and I'll turn it into a post.")
    return {"body": polish(body, category, hi), "cta": cta, "send_as": send_as,
            "suppression_key": trigger.get("suppression_key", trigger.get("id", "")),
            "rationale": f"{why}; used one verifiable signal from the context and one low-effort next step."}
