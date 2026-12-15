"""Code picks the signal and facts; an optional LLM only rewords them."""
import json, os, re, urllib.request

def pct(x): return f"{abs(round(x*100))}%"
def nice(s): return str(s).replace("_", " ")

def who(m):
    i = m.get("identity", {}); n = i.get("owner_first_name")
    if not n: return i.get("name", "there")
    return f"Dr. {n.removeprefix('Dr. ')}" if m.get("category_slug") == "dentists" else n

def offer(m):
    return next((o["title"] for o in m.get("offers", []) if o.get("status") == "active"), None)

def hindi(m, c=None):
    if c: return str(c.get("identity", {}).get("language_pref", "")).startswith("hi")
    return "hi" in m.get("identity", {}).get("languages", [])

def digest(cat, p, kind=None):
    items = cat.get("digest", [])
    ref = p.get("top_item_id") or p.get("digest_item_id") or p.get("alert_id")
    if isinstance(p.get("top_item"), dict): return p["top_item"]
    return next((d for d in items if d.get("id") == ref), None) or next((d for d in items if d.get("kind") == kind), None)

def best_signal(cat, m):
    """For empty or unknown triggers: the strongest TRUE thing about this merchant."""
    perf, peer = m.get("performance", {}), cat.get("peer_stats", {})
    d, agg, loc = perf.get("delta_7d", {}), m.get("customer_aggregate", {}), m["identity"].get("locality", "your area")
    if d.get("calls_pct", 0) <= -0.1:
        return f"your calls are down {pct(d['calls_pct'])} over the last 7 days (your dashboard)", "a Google post to win them back"
    ctr, pc = perf.get("ctr"), peer.get("avg_ctr")
    if ctr and pc and ctr < pc:
        return f"your listing got {perf.get('views')} views in {perf.get('window_days',30)} days, but CTR is {ctr*100:.1f}% against a {pc*100:.1f}% category average", "a sharper Google post to lift it"
    if agg.get("lapsed_180d_plus"):
        return f"{agg['lapsed_180d_plus']} of your customers haven't visited in 180+ days (your records)", "a short win-back WhatsApp for them"
    if d.get("views_pct", 0) >= 0.1:
        return f"your views are up {pct(d['views_pct'])} over 7 days", "a post to turn that attention into calls"
    return f"your listing in {loc} got {perf.get('views')} views and {perf.get('calls')} calls in {perf.get('window_days',30)} days", "a fresh Google post to get more calls"

def merchant_msg(cat, m, t):
    """Returns (why_now_with_fact, thing_we_will_draft)."""
    k, p, o = t.get("kind", ""), t.get("payload", {}), offer(m)
    perf, agg = m.get("performance", {}), m.get("customer_aggregate", {})
    d = digest(cat, p, {"research_digest": "research", "regulation_change": "compliance", "cde_opportunity": "cde"}.get(k))
    if k in ("research_digest", "regulation_change", "cde_opportunity", "supply_alert") and d:
        fact = f"{d['title']} ({d.get('source','category digest')})"
        if d.get("trial_n"): fact += f", {d['trial_n']}-patient study"
        if p.get("deadline_iso"): fact += f"; deadline {p['deadline_iso']}"
        if p.get("affected_batches"): fact += f"; {p.get('molecule')} batches {', '.join(p['affected_batches'])} from {p.get('manufacturer')}"
        if k == "research_digest" and agg.get("high_risk_adult_count"):
            fact += f". Relevant to your {agg['high_risk_adult_count']} high-risk adult patients"
        return fact, {"supply_alert": "the customer notice and a shelf checklist", "regulation_change": "a compliance checklist"}.get(k, "a 3-line summary you can use")
    if p.get("placeholder"): return best_signal(cat, m)
    if k in ("perf_dip", "seasonal_perf_dip"):
        f = f"your {p['metric']} are down {pct(p['delta_pct'])} in {p.get('window','7d').replace('7d','the last 7 days')}"
        if p.get("is_expected_seasonal"):
            return f + f". This looks seasonal ({nice(p.get('season_note',''))}), so I'd hold ad spend and focus on existing members", "a retention message for them"
        return f, "a recovery post" + (f" around {o}" if o else "")
    if k == "perf_spike":
        return f"your {p['metric']} are up {pct(p['delta_pct'])} in {p.get('window','7d').replace('7d','the last 7 days')}" + (f", likely from your {nice(p['likely_driver'])}" if p.get("likely_driver") else ""), "a follow-up post while it's working"
    if k == "renewal_due":
        return f"your {p.get('plan')} plan ends in {p.get('days_remaining')} days (₹{p.get('renewal_amount')}). Last {perf.get('window_days',30)} days: {perf.get('views')} views, {perf.get('calls')} calls", "a summary of what the plan delivered"
    if k == "competitor_opened" and p.get("competitor_name"):
        return f"{p['competitor_name']} opened {p.get('distance_km')} km from you with {p.get('their_offer')}. I wouldn't start a price war" + (f"; your {o} is live" if o else ""), "a post on what makes you worth choosing"
    if k == "ipl_match_today":
        x = digest(cat, {}, "seasonal")
        if not p.get("is_weeknight") and x:
            return f"{p.get('match')} is on today, but it's not a weeknight. I'd skip a dine-in match promo: {x.get('summary','').split('.')[1].strip()} ({x.get('source')})", "a delivery post" + (f" for {o}" if o else "")
        return f"{p.get('match')} at {p.get('venue')} today", "a match-night combo post"
    if k == "review_theme_emerged":
        return f"{p.get('occurrences_30d')} reviews in 30 days mention {nice(p.get('theme'))}" + (f" (“{p['common_quote']}”)" if p.get("common_quote") else ""), "a reply to those reviews"
    if k == "milestone_reached":
        return f"you're at {p.get('value_now')} reviews, just {p.get('milestone_value',0)-p.get('value_now',0)} short of {p.get('milestone_value')}", "a review request to send recent customers"
    if k == "curious_ask_due":
        return f"quick one: what are customers asking for most this week? Your listing had {perf.get('views')} views in {perf.get('window_days',30)} days", "a post around your answer"
    if k == "active_planning_intent":
        return f"picking up your {nice(p.get('intent_topic'))} idea" + (f", building on your {o}" if o else ""), "a one-page offer with tiers for you to edit"
    if k == "winback_eligible":
        return f"{p.get('days_since_expiry')} days since your plan expired, performance is down {pct(p.get('perf_dip_pct',0))} and {p.get('lapsed_customers_added_since_expiry')} more customers have lapsed", "a win-back message for those customers"
    if k == "gbp_unverified":
        return f"your Google profile is still unverified; verification ({nice(p.get('verification_path'))}) has an estimated {pct(p.get('estimated_uplift_pct',0))} uplift", "the step-by-step for it"
    if k == "festival_upcoming":
        return f"{p.get('festival')} is {p.get('days_until')} days away" + (". Too early to discount, but right for planning" if p.get("days_until",0) > 60 else ""), "a simple festive plan"
    if k == "category_seasonal":
        return f"{nice(p.get('season'))} demand shift: {', '.join(nice(x)+'%' for x in p.get('trends',[]))}", "a shelf and Google post plan"
    if k == "dormant_with_vera":
        f, a = best_signal(cat, m); return "it's been a while, so one useful thing: " + f, a
    return best_signal(cat, m)

def customer_msg(cat, m, t, c):
    k, p, o, hi = t.get("kind", ""), t.get("payload", {}), offer(m), hindi(m, c)
    name, biz = c["identity"]["name"].split(" (")[0], m["identity"]["name"]
    rel = c.get("relationship", {})
    slots = p.get("available_slots") or p.get("next_session_options") or []
    why = {"recall_due": f"your {nice(p.get('service_due','follow-up'))} is due",
           "chronic_refill_due": f"your {', '.join(p.get('molecule_list',[])) or 'regular medicines'} refill is due" + (f" (runs out {p['stock_runs_out_iso'][:10]})" if p.get("stock_runs_out_iso") else ""),
           "wedding_package_followup": f"{p.get('days_to_wedding','a few')} days to your wedding, a good time to start skin prep",
           "trial_followup": "hope you enjoyed your trial session",
           "appointment_tomorrow": "a reminder about your appointment tomorrow"}.get(k) or f"it's been a while since your visit on {rel.get('last_visit')}"
    body = f"Hi {name}, {biz} here. {why[0].upper()+why[1:]}."
    if o and k != "appointment_tomorrow": body += f" Current offer: {o}."
    if slots:
        body += " " + " ".join(f"Reply {i} for {s['label']}." for i, s in enumerate(slots[:2], 1)); cta = "multi_choice_slot"
    else:
        body += " Reply YES karein, hum time set kar denge." if hi else " Reply YES and we'll set a time."; cta = "binary_yes_no"
    return body, cta

def consented(t, c):
    scope = " ".join(c.get("consent", {}).get("scope", []))
    need = {"recall_due": "recall", "appointment_tomorrow": "appointment", "chronic_refill_due": "refill"}.get(t.get("kind"))
    return bool(scope) and c.get("preferences", {}).get("reminder_opt_in", True) and (not need or need in scope)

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
