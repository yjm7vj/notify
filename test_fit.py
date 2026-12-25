"""Tests for the role gate, pay gate, target-company gate and resume fit.

Aggregator rows (Simplify listings, policy=tagged):
  - target company + engineering title -> Tier A on the title alone, no fetch
  - off-list company: strong resume fit + stated pay above the floor -> Tier B; else drop
  - off-list, no description yet -> fit-pending (retried next run, not marked seen)
  - off-list non-engineering / off-specialty title -> dropped without a fetch
  - excluded company, wrong season, PhD -> dropped
Curated boards: a non-engineering title is dropped, not pushed.

Run:  python test_fit.py    (exit 0 = all pass)
"""
import watch

FAILS = []
STRONG = ("<h3>What you'll do</h3><p>Build sandboxed Linux environments (namespaces, seccomp) for "
          "RL rollouts and evals of LLM agents. Ship low-latency Python services.</p>"
          "<h3>Qualifications</h3><p>Python, Linux, Docker.</p>"
          "<h3>Pay</h3><p>$50 - $60 per hour</p>")
WEAK = "<h3>What you'll do</h3><p>Maintain internal dashboards in React.</p><h3>Qualifications</h3><p>Python.</p>"


def check(name, got, want):
    if got != want:
        FAILS.append(f"{name}: got {got!r} want {want!r}")


def row(company="Acme Corp", title="Software Engineer Intern", jid="ls:t1", terms=("Summer 2027",),
        loc="San Francisco, CA"):
    return {"id": jid, "company": company, "title": title, "location": loc,
            "url": "https://example.com/job", "category": "Software", "terms": list(terms),
            "posted": 0, "src": "listings", "policy": "tagged"}


def run(job, desc):
    calls = []
    orig, orig_fetch = watch.listing_html, watch.ENRICH_FETCH
    watch.listing_html = lambda url: calls.append(url) or desc
    watch.ENRICH_FETCH = True
    watch.FIT_BUDGET[0] = 5
    try:
        return watch.classify(job, {}), calls
    finally:
        watch.listing_html, watch.ENRICH_FETCH = orig, orig_fetch


def test_target_tier_a():
    for co, title in [("Jane Street", "Software Engineer Intern"), ("Two Sigma", "Quantitative Software Engineer Intern"),
                      ("Modal", "Machine Learning Intern"), ("Google", "Software Engineering Intern, BS")]:
        (dec, _), _ = run(row(company=co, title=title, jid="ls:" + co), WEAK)
        check(f"target {co}", dec, "A")


def test_offlist_strong_fit_tier_b():
    (dec, score), calls = run(row(jid="ls:t2"), STRONG)
    check("off-list strong fit tier", dec, "B")
    check("off-list strong fit fetched", len(calls), 1)


def test_offlist_weak_fit_dropped():
    (res, _) = run(row(jid="ls:t3"), WEAK)
    check("off-list weak fit", res, ("drop", "weak-fit"))


def test_offlist_pending():
    watch.ENRICH_FETCH = False
    res = watch.classify(row(jid="ls:t4"), {})
    check("off-list pending", res, ("drop", "fit-pending"))


def test_offlist_offtarget_no_fetch():
    for title in ["Android Engineer Intern", "Business Operations Intern", "Frontend Developer Intern"]:
        (res, calls) = run(row(title=title, jid="ls:" + title), STRONG)
        check(f"off-target {title}", res[0], "drop")
        check(f"off-target {title} not fetched", len(calls), 0)


def test_hard_drops():
    check("excluded company", run(row(company="IBM", jid="ls:s"), STRONG)[0], ("drop", "excluded"))
    check("wrong season", run(row(company="Citadel", terms=("Fall 2027",), jid="ls:f"), STRONG)[0][1], "season")
    check("phd", run(row(company="Citadel", title="PhD Quant Research Intern", jid="ls:p"), STRONG)[0][0], "drop")
    check("non-eng at target", run(row(company="Citadel", title="Investment Analyst Intern", jid="ls:i"), STRONG)[0][0], "drop")


def curated(title="Software Engineer Intern", desc="", pay=None):
    return watch.classify({"id": "gh:c:1", "company": "databricks", "title": title,
                           "location": "San Francisco, CA", "url": "https://x/1", "terms": None,
                           "posted": 0, "src": "greenhouse", "policy": "curated", "desc": desc,
                           "pay_struct": pay}, {})


def test_role_gate():
    for t in ["Software Engineer Intern", "AI Engineer Intern", "AI/ML Engineer Intern", "AIML Engineer Intern",
              "Machine Learning Engineer Intern", "Software Development Engineer Intern", "SDE Intern",
              "Backend Engineer Intern", "Engineering Intern (Summer 2027)", "Campus AI Research Engineer (Intern)",
              "Machine Learning Intern", "Agentic AI Intern"]:
        check(f"role kept: {t}", curated(t)[0], "A")
    for t in ["Quantitative Trader Intern", "Quantitative Research Intern", "Data Science Intern",
              "Applied Scientist Intern", "Machine Learning Research Intern", "Student Researcher Intern - AI",
              "Electrical Engineer Intern", "ASIC Engineer Intern", "Product Design Intern", "Policy Intern",
              "Technical Writer Intern, Developer Experience", "Developer Relations Intern, Physical AI"]:
        check(f"role dropped: {t}", curated(t), ("drop", "role"))


def test_pay_gate():
    low, ok = ("drop", "low-pay"), "A"
    check("exactly 44 is not better", curated(pay=(44, 44)), low)
    check("45 beats it", curated(pay=(45, 45))[0], ok)
    check("range midpoint below", curated(pay=(34, 50)), low)
    check("range midpoint above", curated(pay=(40, 55))[0], ok)
    check("yearly below", curated(pay=(80000, 90000)), low)
    check("yearly above", curated(pay=(120000, 120000))[0], ok)
    check("monthly below", curated(pay=(7000, 7000)), low)
    check("monthly above", curated(pay=(9000, 9000))[0], ok)
    check("description pay below", curated(desc="Pay: $35 - $45 per hour"), low)
    check("ATS pay beats description", curated(desc="$35 per hour", pay=(60, 60))[0], ok)
    check("unstated kept on curated board", curated()[0], ok)
    unpaid = STRONG.replace("$50 - $60 per hour", "Competitive")
    check("unstated dropped off-list", run(row(jid="ls:np"), unpaid)[0], ("drop", "no-pay"))
    check("unstated kept at target", run(row(company="Google", jid="ls:tp"), unpaid)[0][0], ok)


def test_salary_parsing():
    for text, want in [
        ("salary range for this position is estimated to be $10,500/month.", 60.7),
        ("base pay will be between $4,325/Week (Bachelors), $4,325/Week (PhD)", 108.1),
        ("The annual US base salary range for this role is $130,000 - $169,000.", 71.9),
        ("The annual base pay is expected to be between $90,000 and $120,000 prorated", 50.5),
        ("Monthly Salary of $16,500 plus a signing bonus", 95.4),
        ("salary for this position is $8,250 &amp;ndash; $11,000 monthly.", 55.6),
        ("USA hourly base pay: $60.58<br>USA monthly base pay: $10,500.00", 60.6),
        ("Sunnyvale, CA, USA - 74,885.00 USD Annually", 36.0),
        ("Austin, TX, USA - 109,650.00 USD Annually Seattle", 52.7),
        ("salary is CA$6000 - CA$7500 monthly", None),
        ("Compensation includes a housing stipend of $5,000 per month", None),
        ("We raised $150,000,000 last year", None),
        ("401k and $5,000 per year learning budget", None)]:
        got = watch.extract_pay(text)
        check(f"salary: {text[:40]}", got and round(got, 1), want)


def test_us_locations():
    for loc, want in [("Dublin, IE", "unknown"), ("Zurich, CH", "unknown"), ("Toronto, ON, CA", "tierb"),
                      ("San Francisco, CA, US; Seattle, WA, US", "us"), ("Reston, VA", "us"), ("Austin, TX", "us")]:
        check(f"geo {loc}", watch.geo_tier(loc), want)


def test_stale_signals_refetched():
    cached = {"ls:old": {"core_fit": 99, "pay": 99}}
    orig, watch.ENRICH_FETCH = watch.ENRICH_FETCH, False
    try:
        check("signals from old keywords ignored", watch.classify(row(jid="ls:old"), cached), ("drop", "fit-pending"))
    finally:
        watch.ENRICH_FETCH = orig


def test_curated_nonengineering_dropped():
    job = {"id": "gh:x:1", "company": "databricks", "title": "Recruiting Coordinator Intern",
           "location": "San Francisco, CA", "url": "https://x/1", "terms": None, "posted": 0,
           "src": "greenhouse", "policy": "curated", "desc": ""}
    check("curated recruiting", watch.classify(job, {})[0], "drop")
    job = {**job, "id": "gh:x:2", "title": "Business Development Intern"}
    check("curated BD", watch.classify(job, {})[0], "drop")
    job = {**job, "id": "gh:x:3", "title": "Software Engineering Intern"}
    check("curated SWE", watch.classify(job, {})[0], "A")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    if FAILS:
        print("\n".join(FAILS))
        raise SystemExit(f"FAIL - {len(FAILS)} check(s)")
    print("OK - all fit tests passed")
