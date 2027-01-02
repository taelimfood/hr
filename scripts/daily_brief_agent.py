#!/usr/bin/env python3
"""
태림인사총무HR · 2단계 GitHub Actions 아침 브리핑 & 정적 캐시 자동화 에이전트
- 외부 패키지 설치 0개 (Python 3.11 표준 라이브러리 전용)
- 기능 1: 파주시 파평면(태림에프웰) 실시간 날씨 + 7개국 송금 환율 + 오늘/내일 식단 수집 -> data/daily_cache.json
- 기능 2: 주 52시간 위험/초과자, 촉탁직 10개월 만료 임박(D-30), 긴급 위생복 미처리, 미답변 건의 스캔
- 기능 3: 매일 아침 07:30 KST(또는 수동 실행 시) 인사총무팀 이메일(Gmail SMTP) 자동 브리핑 발송
"""

import os
import re
import json
import ssl
import smtplib
import urllib.request
import urllib.error
from datetime import datetime, date, timedelta, timezone
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

KST = timezone(timedelta(hours=9))
NOW_KST = datetime.now(KST)
TODAY_ISO = NOW_KST.strftime("%Y-%m-%d")
TOMORROW_ISO = (NOW_KST + timedelta(days=1)).strftime("%Y-%m-%d")

FACTORY_LAT = 37.9045
FACTORY_LNG = 126.8355
CACHE_PATH = os.path.join("data", "daily_cache.json")

KEEP_CURRENCIES = [
    "VND", "THB", "RUB", "KZT", "NPR", "MMK", "USD",
    "CNY", "JPY", "PHP", "IDR", "UZS", "KHR", "BDT", "LKR"
]

FALLBACK_FX = {
    "VND": 18.2, "MMK": 1.52, "THB": 0.0245, "NPR": 0.097,
    "RUB": 0.068, "KZT": 0.355, "USD": 0.00071
}


def http_get_json(url: str, timeout: int = 25):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "TaelimHR-DailyBriefAgent/2.0",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw)


def fetch_weather():
    base = (
        f"https://api.open-meteo.com/v1/forecast"
        f"?latitude={FACTORY_LAT}&longitude={FACTORY_LNG}"
        f"&current=temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,is_day"
        f"&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max"
        f"&timezone=Asia%2FSeoul&forecast_days=1"
    )
    js = None
    for url in (base + "&models=kma_seamless", base):
        try:
            data = http_get_json(url, timeout=18)
            if isinstance(data, dict) and isinstance(data.get("current", {}).get("temperature_2m"), (int, float)):
                js = data
                break
        except Exception as e:
            print(f"[weather] fetch warning ({url[:60]}...): {e}")

    if not js:
        return None

    c = js.get("current", {})
    d = js.get("daily", {})

    def first_num(arr):
        if isinstance(arr, list) and arr and isinstance(arr[0], (int, float)):
            return arr[0]
        return None

    return {
        "temp": c.get("temperature_2m"),
        "feels": c.get("apparent_temperature", c.get("temperature_2m")),
        "hum": c.get("relative_humidity_2m"),
        "wind": c.get("wind_speed_10m"),
        "isDay": c.get("is_day", 1),
        "tMax": first_num(d.get("temperature_2m_max")),
        "tMin": first_num(d.get("temperature_2m_min")),
        "pop": first_num(d.get("precipitation_probability_max")),
        "code": int(c.get("weather_code", 0) or 0),
        "ts": int(NOW_KST.timestamp() * 1000),
        "source": "github-agent",
    }


def classify_weather_ko(w):
    if not w:
        return "정보 없음", "출퇴근길 안전에 유의하세요."
    code = int(w.get("code", 0) or 0)
    temp = float(w.get("temp", 15) or 15)
    if code in (71, 73, 75, 77, 85, 86):
        return "눈 내림 ❄️", "눈길 출퇴근 미끄럼 주의하세요!"
    if code in (51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99):
        return "비 내림 🌧️", "우산 챙기시고 빗길 조심하세요!"
    if temp >= 28:
        return "폭염·더움 ☀️", "물 자주 드시고 현장 온열질환 예방하세요!"
    if temp <= 0:
        return "영하·한파 🥶", "영하권 추위! 방한복·미끄럼 주의하세요."
    if code in (2, 3, 45, 48):
        return "구름·흐림 ⛅", "오늘도 안전하고 힘찬 하루 되세요!"
    return "맑음 ☀️", "화창한 날씨! 오늘도 안전 작업 화이팅!"


def fetch_fx():
    try:
        js = http_get_json("https://open.er-api.com/v6/latest/KRW", timeout=18)
        if js.get("result") == "success" and isinstance(js.get("rates"), dict):
            rates = {k: js["rates"][k] for k in KEEP_CURRENCIES if k in js["rates"]}
            for k, v in FALLBACK_FX.items():
                rates.setdefault(k, v)
            return {
                "rates": rates,
                "updated": NOW_KST.strftime("%-m/%-d %H:%M 기준") if os.name != "nt" else f"{NOW_KST.month}/{NOW_KST.day} {NOW_KST.strftime('%H:%M')} 기준",
                "ts": int(NOW_KST.timestamp() * 1000),
                "source": "github-agent",
            }
    except Exception as e:
        print(f"[fx] fetch warning: {e}")
    return None


def fetch_apps_script_data(api_url: str):
    if not api_url:
        print("[hr] APPS_SCRIPT_URL secret not set — skipping HR sheet scan.")
        return None, None
    sep = "&" if "?" in api_url else "?"
    fast_data, heavy_data = None, None
    try:
        fast_data = http_get_json(f"{api_url}{sep}stage=fast&lite=1&role=admin&nocache=1", timeout=40)
        print(f"[hr] fast stage ok={bool(fast_data and fast_data.get('ok'))}")
    except Exception as e:
        print(f"[hr] fast stage fetch failed: {e}")
    try:
        heavy_data = http_get_json(f"{api_url}{sep}stage=heavy&lite=1&role=admin&nocache=1", timeout=50)
        print(f"[hr] heavy stage ok={bool(heavy_data and heavy_data.get('ok'))}")
    except Exception as e:
        print(f"[hr] heavy stage fetch failed: {e}")
    return fast_data, heavy_data


def calc_choktak_dday(hire_str: str):
    s = str(hire_str or "").strip()[:10]
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return None
    y, m, d = map(int, s.split("-"))
    target_m0 = (m - 1) + 10
    end_y = y + (target_m0 // 12)
    end_m = (target_m0 % 12) + 1
    # last day of end_m
    next_m = date(end_y + (1 if end_m == 12 else 0), 1 if end_m == 12 else end_m + 1, 1)
    last_day = (next_m - timedelta(days=1)).day
    end_dt = date(end_y, end_m, min(d, last_day)) - timedelta(days=1)
    rehire_dt = end_dt + timedelta(days=4)
    today_dt = NOW_KST.date()
    dday = (end_dt - today_dt).days
    return {
        "end": end_dt.isoformat(),
        "rehire": rehire_dt.isoformat(),
        "dday": dday,
    }


def is_choktak_emp(emp):
    # emp tuple: [code, name, dept, ..., status/memo]
    joined = " ".join(str(x or "") for x in emp)
    return "촉탁" in joined


def analyze_hr_briefing(fast_data, heavy_data):
    brief = {
        "urgentUniforms": [],
        "pendingCount": 0,
        "pendingByType": {},
        "unansweredSugs": [],
        "otOver": [],
        "otDanger": [],
        "otWarn48": [],
        "otWeekLabel": "",
        "choktakSoon": [],
        "birthdaysToday": [],
        "todayMeal": None,
        "tomorrowMeal": None,
        "pinnedNotices": [],
        "activeEmpCount": 0,
    }
    if not isinstance(fast_data, dict) or not fast_data.get("ok"):
        return brief

    employees = fast_data.get("employees") or []
    active_emps = []
    for e in employees:
        if not isinstance(e, list) or len(e) < 3:
            continue
        status = str(e[7] if len(e) > 7 else "재직").strip()
        if status == "퇴사":
            continue
        active_emps.append(e)
    brief["activeEmpCount"] = len(active_emps)

    # 1) Birthdays today (MM-DD from emp[6] YYMMDD)
    today_mmdd = NOW_KST.strftime("%m%d")
    for e in active_emps:
        dob = re.sub(r"\D", "", str(e[6] if len(e) > 6 else ""))
        if len(dob) >= 6 and dob[2:6] == today_mmdd:
            brief["birthdaysToday"].append({"name": str(e[1]), "dept": str(e[2] or "")})

    # 2) Choktak contract expiry within D-30 (or expired within -14 days)
    for e in active_emps:
        if not is_choktak_emp(e):
            continue
        hire = str(e[5] if len(e) > 5 else "")
        ct = calc_choktak_dday(hire)
        if ct and -14 <= ct["dday"] <= 30:
            brief["choktakSoon"].append({
                "name": str(e[1]),
                "dept": str(e[2] or ""),
                "hire": hire[:10],
                "end": ct["end"],
                "rehire": ct["rehire"],
                "dday": ct["dday"],
            })
    brief["choktakSoon"].sort(key=lambda x: x["dday"])

    # 3) Requests: urgent uniforms & pending approvals
    requests = fast_data.get("requests") or []
    for r in requests:
        if not isinstance(r, dict):
            continue
        status = str(r.get("status") or "").strip()
        if status in ("반려", "취소", "완료", "지급완료", "승인완료", "발급완료"):
            continue
        is_admin_done = bool(r.get("adminOk"))
        rtype = str(r.get("type") or r.get("kind") or "신청")
        if not is_admin_done:
            brief["pendingCount"] += 1
            brief["pendingByType"][rtype] = brief["pendingByType"].get(rtype, 0) + 1
        is_urgent = bool(r.get("urgent") or r.get("isUrgent") or "긴급" in str(r.get("reason") or ""))
        if is_urgent and not is_admin_done:
            brief["urgentUniforms"].append({
                "dept": str(r.get("dept") or ""),
                "name": str(r.get("name") or ""),
                "detail": str(r.get("itemsSummary") or r.get("detail") or r.get("reason") or "긴급 위생복"),
                "date": str(r.get("createdAt") or r.get("date") or "")[:16],
            })

    # 4) Unanswered suggestions
    for s in (fast_data.get("suggestions") or []):
        if not isinstance(s, dict):
            continue
        if not str(s.get("reply") or "").strip():
            brief["unansweredSugs"].append({
                "id": str(s.get("id") or ""),
                "cat": str(s.get("category") or "건의"),
                "title": "🔒 비공개 건의" if s.get("isPrivate") else str(s.get("title") or "(제목 없음)"),
                "date": str(s.get("createdAt") or "")[:10],
            })

    # 5) Meals (today & tomorrow)
    for m in (fast_data.get("meals") or []):
        if not isinstance(m, dict):
            continue
        dt = str(m.get("date") or "").strip()[:10]
        if dt == TODAY_ISO:
            brief["todayMeal"] = {
                "date": dt,
                "lunch": str(m.get("lunch") or "").strip(),
                "dinner": str(m.get("dinner") or "").strip(),
                "note": str(m.get("note") or "").strip(),
            }
        elif dt == TOMORROW_ISO:
            brief["tomorrowMeal"] = {
                "date": dt,
                "lunch": str(m.get("lunch") or "").strip(),
                "dinner": str(m.get("dinner") or "").strip(),
                "note": str(m.get("note") or "").strip(),
            }

    # 6) Top 3 pinned / recent notices (titles only — public safe)
    notices = [n for n in (fast_data.get("notices") or []) if isinstance(n, dict)]
    notices.sort(key=lambda n: (0 if n.get("pinned") else 1, str(n.get("date") or "")), reverse=False)
    pinned = [n for n in notices if n.get("pinned")] + [n for n in notices if not n.get("pinned")]
    brief["pinnedNotices"] = [
        {"title": str(n.get("title") or ""), "cat": str(n.get("category") or "안내"), "date": str(n.get("date") or "")[:10]}
        for n in pinned[:3] if n.get("title")
    ]

    # 7) Weekly 52-hour analysis from heavy stage
    if isinstance(heavy_data, dict) and heavy_data.get("ok"):
        rbm = heavy_data.get("recordsByMonth") or {}
        records = heavy_data.get("records") or {}
        yr = int(heavy_data.get("workYear") or NOW_KST.year)
        mo = int(heavy_data.get("workMonth") or NOW_KST.month)
        if rbm:
            latest_ym = sorted(rbm.keys(), reverse=True)[0]
            m_ym = re.match(r"^(\d{4})-(\d{2})$", str(latest_ym))
            if m_ym:
                yr, mo = int(m_ym.group(1)), int(m_ym.group(2))
                records = rbm[latest_ym] or {}

        if isinstance(records, dict) and records:
            first_dow_mon = date(yr, mo, 1).weekday()  # Mon=0 .. Sun=6
            week_of = lambda d: ((d - 1 + first_dow_mon) // 7) + 1
            latest_day = 0
            for arr in records.values():
                for r in (arr or []):
                    try:
                        dd = int(r[0] or 0)
                        ht = float(r[3] or 0)
                        if dd > latest_day and (ht > 0 or str(r[1] or "").strip()):
                            latest_day = dd
                    except Exception:
                        pass
            latest_wk = week_of(latest_day) if latest_day > 0 else 0
            if latest_wk > 0:
                brief["otWeekLabel"] = f"{yr}년 {mo}월 {latest_wk}주차 ({mo}/{latest_day} 기준)"
                emp_dept_map = {str(e[1]).strip(): str(e[2] or "미지정") for e in active_emps}
                for nm, recs in records.items():
                    if nm not in emp_dept_map:
                        continue
                    wk_tot = 0.0
                    wk_ot = 0.0
                    for r in (recs or []):
                        try:
                            dd = int(r[0] or 0)
                            if week_of(dd) == latest_wk:
                                wk_tot += float(r[3] or 0)
                                wk_ot += max(0.0, float(r[5] or 0))
                        except Exception:
                            pass
                    wk_tot = round(wk_tot, 1)
                    wk_ot = round(wk_ot, 1)
                    item = {"name": nm, "dept": emp_dept_map[nm], "wkTot": wk_tot, "wkOt": wk_ot}
                    if wk_tot > 52 or wk_ot > 12:
                        brief["otOver"].append(item)
                    elif wk_tot >= 50 or wk_ot >= 10:
                        brief["otDanger"].append(item)
                    elif wk_tot >= 48 or wk_ot >= 8:
                        brief["otWarn48"].append(item)

                brief["otOver"].sort(key=lambda x: x["wkTot"], reverse=True)
                brief["otDanger"].sort(key=lambda x: x["wkTot"], reverse=True)
                brief["otWarn48"].sort(key=lambda x: x["wkTot"], reverse=True)

    return brief


def load_prev_cache():
    if os.path.exists(CACHE_PATH):
        try:
            with open(CACHE_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_public_cache(weather, fx, brief):
    prev = load_prev_cache()
    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    # Public-safe cache ONLY (Zero employee PII, zero salaries, zero private suggestions!)
    payload = {
        "schemaVersion": "2.0",
        "updatedAt": NOW_KST.isoformat(timespec="seconds"),
        "updatedLabel": NOW_KST.strftime("%Y-%m-%d %H:%M KST"),
        "date": TODAY_ISO,
        "weather": weather or prev.get("weather"),
        "fx": fx or prev.get("fx"),
        "todayMeal": brief["todayMeal"] if brief["todayMeal"] is not None else prev.get("todayMeal"),
        "tomorrowMeal": brief["tomorrowMeal"] if brief["tomorrowMeal"] is not None else prev.get("tomorrowMeal"),
        "notices": brief["pinnedNotices"] if brief["pinnedNotices"] else prev.get("notices", []),
        "summary": {
            "otWeekLabel": brief["otWeekLabel"] or prev.get("summary", {}).get("otWeekLabel", ""),
            "otOverCount": len(brief["otOver"]),
            "otDangerCount": len(brief["otDanger"]),
            "choktakSoonCount": len(brief["choktakSoon"]),
            "urgentUniformCount": len(brief["urgentUniforms"]),
            "pendingApprovalCount": brief["pendingCount"],
            "unansweredSugCount": len(brief["unansweredSugs"]),
            "birthdayTodayCount": len(brief["birthdaysToday"]),
        },
    }
    with open(CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"[cache] Saved {CACHE_PATH} ({NOW_KST.strftime('%Y-%m-%d %H:%M KST')})")
    return payload


def build_email_html(weather, brief, portal_url: str):
    w_cond, w_tip = classify_weather_ko(weather)
    w_temp = f"{weather['temp']:.1f}°C (최저 {weather.get('tMin', '-')}° / 최고 {weather.get('tMax', '-')}°)" if weather else "조회 지연"
    admin_link = portal_url.replace("index.html", "admin.html") if portal_url else ""

    def section(title, color, body_html):
        return (
            f'<div style="margin:14px 0;padding:14px 16px;border-radius:12px;'
            f'border-left:4px solid {color};background:#F8FAFC;border-top:1px solid #E2E8F0;border-right:1px solid #E2E8F0;border-bottom:1px solid #E2E8F0;">'
            f'<div style="font-size:14px;font-weight:800;color:#0F172A;margin-bottom:8px;">{title}</div>'
            f'{body_html}</div>'
        )

    parts = []
    # 1. Urgent uniforms
    if brief["urgentUniforms"]:
        rows = "".join(
            f"<li style='margin:4px 0;'><b>[{u['dept']}] {u['name']}</b> — {u['detail']} <span style='color:#64748B;'>({u['date']})</span></li>"
            for u in brief["urgentUniforms"][:10]
        )
        parts.append(section(f"🚨 미처리 긴급 위생복 ({len(brief['urgentUniforms'])}건)", "#DC2626", f"<ul style='margin:0;padding-left:18px;font-size:13px;'>{rows}</ul>"))

    # 2. 52h Overtime
    ot_total = len(brief["otOver"]) + len(brief["otDanger"]) + len(brief["otWarn48"])
    if ot_total > 0:
        lines = []
        for x in brief["otOver"][:8]:
            lines.append(f"<li style='color:#B91C1C;font-weight:700;'>[초과] {x['dept']} {x['name']} — 주 {x['wkTot']}h (연장 {x['wkOt']}h)</li>")
        for x in brief["otDanger"][:8]:
            lines.append(f"<li style='color:#C2410C;font-weight:700;'>[위험] {x['dept']} {x['name']} — 주 {x['wkTot']}h (연장 {x['wkOt']}h)</li>")
        for x in brief["otWarn48"][:6]:
            lines.append(f"<li style='color:#B45309;'>[임박 48h+] {x['dept']} {x['name']} — 주 {x['wkTot']}h (연장 {x['wkOt']}h)</li>")
        parts.append(section(
            f"⚠️ 주 52시간 관리 주의·초과 ({brief['otWeekLabel'] or '최근 주차'}) — 초과 {len(brief['otOver'])} / 위험 {len(brief['otDanger'])} / 임박 {len(brief['otWarn48'])}명",
            "#EA580C",
            f"<ul style='margin:0;padding-left:18px;font-size:13px;'>{''.join(lines)}</ul>"
        ))
    else:
        parts.append(section("✅ 주 52시간 관리 현황", "#059669", "<div style='font-size:13px;color:#065F46;'>주 48시간 이상 주의·초과 인원이 없습니다.</div>"))

    # 3. Choktak expiry
    if brief["choktakSoon"]:
        rows = "".join(
            f"<li style='margin:4px 0;'><b>[{c['dept']}] {c['name']}</b> — 만료 {c['end']} (<b>{'만료경과 D+' + str(abs(c['dday'])) if c['dday'] < 0 else 'D-' + str(c['dday'])}</b> · 권장 재입사 {c['rehire']})</li>"
            for c in brief["choktakSoon"][:10]
        )
        parts.append(section(f"📅 촉탁직(10개월) 계약 만료 임박 ({len(brief['choktakSoon'])}명)", "#7C3AED", f"<ul style='margin:0;padding-left:18px;font-size:13px;'>{rows}</ul>"))

    # 4. Pending approvals & suggestions
    p_desc = ", ".join(f"{k} {v}건" for k, v in brief["pendingByType"].items()) or "대기 없음"
    sug_html = ""
    if brief["unansweredSugs"]:
        s_items = "".join(f"<li>[{s['cat']}] {s['title']} ({s['date']})</li>" for s in brief["unansweredSugs"][:5])
        sug_html = f"<div style='margin-top:8px;'><b>미답변 익명 건의 ({len(brief['unansweredSugs'])}건):</b><ul style='margin:4px 0 0;padding-left:18px;'>{s_items}</ul></div>"
    parts.append(section(
        f"📋 결재 대기 ({brief['pendingCount']}건) · 미답변 건의 ({len(brief['unansweredSugs'])}건)",
        "#0168B7",
        f"<div style='font-size:13px;'>결재 대기 내역: <b>{p_desc}</b>{sug_html}</div>"
    ))

    # 5. Today's meal & birthdays
    m_txt = "미등록"
    if brief["todayMeal"]:
        tm = brief["todayMeal"]
        m_txt = f"중식: {tm['lunch'] or '-'}<br>석식: {tm['dinner'] or '-'}"
    b_txt = ", ".join(f"{b['name']}({b['dept']})" for b in brief["birthdaysToday"]) if brief["birthdaysToday"] else "없음"
    parts.append(section(
        "🍽️ 오늘의 식단 · 🎂 생일자",
        "#0D9488",
        f"<div style='font-size:13px;line-height:1.6;'>{m_txt}<div style='margin-top:6px;'>🎂 오늘 생일자: <b>{b_txt}</b></div></div>"
    ))

    cta_html = (
        f'<div style="margin-top:18px;text-align:center;">'
        f'<a href="{admin_link}" style="display:inline-block;padding:11px 22px;background:#0168B7;color:#FFFFFF;'
        f'text-decoration:none;border-radius:10px;font-weight:800;font-size:14px;">관리자 콘솔 바로 열기 →</a></div>'
    ) if admin_link else ""

    return f"""<!DOCTYPE html>
<html lang="ko"><body style="margin:0;padding:18px;background:#EEF2F7;font-family:'Malgun Gothic',sans-serif;color:#0F172A;">
  <div style="max-width:620px;margin:0 auto;background:#FFFFFF;border-radius:16px;padding:22px 24px;border:1px solid #CBD5E1;">
    <div style="border-bottom:2px solid #0168B7;padding-bottom:12px;margin-bottom:14px;">
      <div style="font-size:11px;font-weight:800;color:#0168B7;">태림인사총무HR 자동 아침 브리핑</div>
      <div style="font-size:20px;font-weight:900;margin-top:3px;">{NOW_KST.strftime('%Y년 %m월 %d일')} 인사총무 현황 요약</div>
      <div style="font-size:13px;color:#475569;margin-top:6px;">🌤️ 파평면(태림에프웰): <b>{w_cond} · {w_temp}</b> — {w_tip}</div>
    </div>
    {''.join(parts)}
    {cta_html}
    <div style="margin-top:18px;padding-top:10px;border-top:1px solid #E2E8F0;font-size:11px;color:#94A3B8;text-align:center;">
      본 메일은 GitHub Actions 태림HR 자동화 에이전트에서 {NOW_KST.strftime('%Y-%m-%d %H:%M KST')} 기준으로 발송되었습니다.
    </div>
  </div>
</body></html>"""


def send_briefing_email(weather, brief):
    smtp_user = os.environ.get("SMTP_USER", "").strip()
    smtp_pass = os.environ.get("SMTP_APP_PASSWORD", "").strip()
    to_raw = os.environ.get("HR_ALERT_EMAIL", "").strip() or smtp_user
    portal_url = os.environ.get("PORTAL_URL", "").strip()

    if not smtp_user or not smtp_pass or not to_raw:
        print("[email] SMTP_USER / SMTP_APP_PASSWORD / HR_ALERT_EMAIL not configured — skipping email send.")
        return False

    recipients = [x.strip() for x in re.split(r"[,;\s]+", to_raw) if "@" in x]
    if not recipients:
        print("[email] No valid recipient emails found.")
        return False

    urgent_prefix = f"🚨긴급{len(brief['urgentUniforms'])} · " if brief["urgentUniforms"] else ""
    ot_cnt = len(brief["otOver"]) + len(brief["otDanger"])
    subject = f"[태림HR 아침브리핑] {urgent_prefix}{NOW_KST.strftime('%m/%d')} 결재대기 {brief['pendingCount']}건 · 52h위험 {ot_cnt}명"

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = f"태림인사총무HR 알림 <{smtp_user}>"
    msg["To"] = ", ".join(recipients)
    msg.attach(MIMEText(build_email_html(weather, brief, portal_url), "html", "utf-8"))

    ctx = ssl.create_default_context()
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ctx, timeout=25) as server:
        server.login(smtp_user, smtp_pass)
        server.sendmail(smtp_user, recipients, msg.as_string())
    print(f"[email] Morning briefing sent to {len(recipients)} recipient(s).")
    return True


def should_send_email():
    force = str(os.environ.get("FORCE_EMAIL", "")).lower() in ("true", "1", "yes")
    if force:
        return True
    sched = str(os.environ.get("EVENT_SCHEDULE", "")).strip()
    # Morning schedule is '30 22 * * *' UTC (= 07:30 KST)
    if sched == "30 22 * * *":
        return True
    # Also allow if manually invoked locally between 07:00 and 08:30 KST
    return sched == "" and (7 <= NOW_KST.hour <= 8)


def main():
    print(f"=== TaelimHR Daily Brief Agent ({NOW_KST.strftime('%Y-%m-%d %H:%M KST')}) ===")
    weather = fetch_weather()
    fx = fetch_fx()
    api_url = os.environ.get("APPS_SCRIPT_URL", "").strip()
    fast_data, heavy_data = fetch_apps_script_data(api_url)
    brief = analyze_hr_briefing(fast_data, heavy_data)
    save_public_cache(weather, fx, brief)

    if should_send_email():
        try:
            send_briefing_email(weather, brief)
        except Exception as e:
            print(f"[email] Failed to send briefing email (non-fatal): {e}")
    else:
        print("[email] Cache-refresh run — email skipped (morning 07:30 KST only).")


if __name__ == "__main__":
    main()
