"""Grim weather hand 🌦️ OpenWeather current + forecast.

Key: OPENWEATHER_API_KEY from ENV dialog (~/.config/grim/.env),
never logged, never in a URL that gets printed (errors redact it).
Any city worldwide; Pakistan small/big cities + Roman Urdu aliases
resolve to canonical names, then OpenWeather geocoding finds exact
coordinates so 'Rahim Yar Khan' type small cities work too.
Stdlib only (urllib) — no new dependency, fast.
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.openweathermap.org"
SETUP = ("OPENWEATHER_API_KEY set nahi hai bro. Island pill par "
         "long-press / tray menu -> ENV dialog -> OPENWEATHER_API_KEY "
         "paste karo (openweathermap.org free key), Save karo, phir "
         "dobara bolo 'Lahore ka weather batao'.")

# Roman Urdu / common spellings -> canonical city, country hint PK.
ALIASES = {
    "rahim yar khan": ("Rahim Yar Khan", "PK"), "ry khan": ("Rahim Yar Khan", "PK"),
    "rahimyar khan": ("Rahim Yar Khan", "PK"), "r y khan": ("Rahim Yar Khan", "PK"),
    "lahore": ("Lahore", "PK"), "lahor": ("Lahore", "PK"),
    "karachi": ("Karachi", "PK"), "krachi": ("Karachi", "PK"),
    "islamabad": ("Islamabad", "PK"), "islambad": ("Islamabad", "PK"),
    "rawalpindi": ("Rawalpindi", "PK"), "pindi": ("Rawalpindi", "PK"),
    "faisalabad": ("Faisalabad", "PK"), "lyallpur": ("Faisalabad", "PK"),
    "multan": ("Multan", "PK"), "hyderabad": ("Hyderabad", "PK"),
    "peshawar": ("Peshawar", "PK"), "quetta": ("Quetta", "PK"),
    "gujranwala": ("Gujranwala", "PK"), "sialkot": ("Sialkot", "PK"),
    "bahawalpur": ("Bahawalpur", "PK"), "sargodha": ("Sargodha", "PK"),
    "sukkur": ("Sukkur", "PK"), "larkana": ("Larkana", "PK"),
    "sheikhupura": ("Sheikhupura", "PK"), "jhang": ("Jhang", "PK"),
    "dera ghazi khan": ("Dera Ghazi Khan", "PK"), "dg khan": ("Dera Ghazi Khan", "PK"),
    "gujrat": ("Gujrat", "PK"), "sahiwal": ("Sahiwal", "PK"),
    "wah cantt": ("Wah Cantonment", "PK"), "mardan": ("Mardan", "PK"),
    "kasur": ("Kasur", "PK"), "okara": ("Okara", "PK"),
    "mingora": ("Mingora", "PK"), "nawabshah": ("Nawabshah", "PK"),
    "chiniot": ("Chiniot", "PK"), "kotri": ("Kotri", "PK"),
    "kamoke": ("Kamoke", "PK"), "hafizabad": ("Hafizabad", "PK"),
    "sadiqabad": ("Sadiqabad", "PK"), "mirpur khas": ("Mirpur Khas", "PK"),
    "burewala": ("Burewala", "PK"), "kohat": ("Kohat", "PK"),
    "khanewal": ("Khanewal", "PK"), "dera ismail khan": ("Dera Ismail Khan", "PK"),
    "di khan": ("Dera Ismail Khan", "PK"), "turbat": ("Turbat", "PK"),
    "muzaffargarh": ("Muzaffargarh", "PK"), "abbottabad": ("Abbottabad", "PK"),
    "mandi bahauddin": ("Mandi Bahauddin", "PK"), "shikarpur": ("Shikarpur", "PK"),
    "jacobabad": ("Jacobabad", "PK"), "khanpur": ("Khanpur", "PK"),
    "khuzdar": ("Khuzdar", "PK"), "pakpattan": ("Pakpattan", "PK"),
    "hub": ("Hub", "PK"), "daska": ("Daska", "PK"),
    "gojra": ("Gojra", "PK"), "muridke": ("Muridke", "PK"),
    "bahawalnagar": ("Bahawalnagar", "PK"), "samundri": ("Samundri", "PK"),
    "tando adam": ("Tando Adam", "PK"), "jhelum": ("Jhelum", "PK"),
    "khairpur": ("Khairpur", "PK"), "chakwal": ("Chakwal", "PK"),
    "muzaffarabad": ("Muzaffarabad", "PK"), "mirpur": ("Mirpur", "PK"),
    "gilgit": ("Gilgit", "PK"), "skardu": ("Skardu", "PK"),
    "swat": ("Mingora", "PK"), "murree": ("Murree", "PK"),
    "gwadar": ("Gwadar", "PK"), "attock": ("Attock", "PK"),
    "vehari": ("Vehari", "PK"), "lodhran": ("Lodhran", "PK"),
    "ar ifwala": ("Arifwala", "PK"), "arifwala": ("Arifwala", "PK"),
    "chishtian": ("Chishtian", "PK"), "hasilpur": ("Hasilpur", "PK"),
    "liaquatpur": ("Liaquatpur", "PK"), "zahirabad": ("Zahir Pir", "PK"),
    "zahir pir": ("Zahir Pir", "PK"), "sadiq abad": ("Sadiqabad", "PK"),
}


def _key() -> str:
    return os.environ.get("OPENWEATHER_API_KEY", "").strip()


def _get(path: str, params: dict, timeout: float = 12.0) -> dict:
    params = dict(params, appid=_key(), units="metric")
    url = API + path + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "Grim/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise RuntimeError("OpenWeather key ghalat/activate nahi hui "
                               "(401). ENV dialog mein key check karo, "
                               "nayi key ko active honay mein kuch "
                               "ghantay lag sakte hain.") from None
        if e.code == 404:
            raise RuntimeError("city nahi mili (404)") from None
        raise RuntimeError(f"OpenWeather error {e.code}") from None
    except Exception as e:  # network etc — never leak key in message
        raise RuntimeError(f"weather network fail: {type(e).__name__}") from None


def resolve_city(city: str) -> tuple:
    """(canonical_name, country_or_empty). Roman Urdu aliases first."""
    c = " ".join(str(city or "").strip().lower().split())
    c = c.replace(" ka weather", "").replace(" weather", "").strip()
    if c in ALIASES:
        return ALIASES[c]
    return (str(city or "").strip(), "")


def _geocode(city: str) -> dict:
    name, country = resolve_city(city)
    if not name:
        raise RuntimeError("city ka naam batao bro, jaise Lahore")
    q = f"{name},{country}" if country else name
    data = _get("/geo/1.0/direct", {"q": q, "limit": 5})
    if not isinstance(data, list) or not data:
        # retry bare name (small city may geocode without country)
        data = _get("/geo/1.0/direct", {"q": name, "limit": 5})
    if not isinstance(data, list) or not data:
        raise RuntimeError(f"'{name}' city nahi mili — spelling ya "
                           "qareebi bara sheher batao")
    pick = data[0]
    if country:
        for d in data:
            if str(d.get("country", "")).upper() == country:
                pick = d
                break
    return pick


def _fmt_current(place: dict, w: dict) -> tuple:
    main = w.get("main") or {}
    wind = w.get("wind") or {}
    cond = ((w.get("weather") or [{}])[0].get("description") or "").title()
    city = place.get("name") or w.get("name") or "City"
    country = place.get("country") or (w.get("sys") or {}).get("country") or ""
    temp = round(float(main.get("temp", 0)))
    feels = round(float(main.get("feels_like", temp)))
    rows = [
        ("Sheher", f"{city}, {country}".strip(", ")),
        ("Temperature", f"{temp}°C"),
        ("Feels like", f"{feels}°C"),
        ("Condition", cond or "-"),
        ("Humidity", f"{main.get('humidity', '-')} %"),
        ("Wind", f"{wind.get('speed', '-')} m/s"),
        ("Pressure", f"{main.get('pressure', '-')} hPa"),
    ]
    voice = (f"Bro, {city} mein abhi {temp} degree hai, feels like "
             f"{feels}, condition {cond.lower() if cond else 'clear'}, "
             f"humidity {main.get('humidity', '-')} percent, hawa "
             f"{wind.get('speed', '-')} meter per second.")
    return voice, rows


def weather(city: str = "Lahore", forecast: bool = False) -> dict:
    """{voice, rows, title} or {error}. Never raises, never logs key."""
    if not _key():
        return {"error": SETUP}
    try:
        place = _geocode(city)
        lat, lon = place["lat"], place["lon"]
        cur = _get("/data/2.5/weather", {"lat": lat, "lon": lon})
        voice, rows = _fmt_current(place, cur)
        if forecast:
            fc = _get("/data/2.5/forecast",
                      {"lat": lat, "lon": lon, "cnt": 40})
            days = {}
            for item in fc.get("list") or []:
                day = str(item.get("dt_txt", ""))[:10]
                if not day:
                    continue
                t = float((item.get("main") or {}).get("temp", 0))
                cond = ((item.get("weather") or [{}])[0]
                        .get("main") or "")
                d = days.setdefault(day, {"lo": t, "hi": t, "cond": cond})
                d["lo"], d["hi"] = min(d["lo"], t), max(d["hi"], t)
            fc_rows = [(day[5:], f"{round(v['lo'])}–{round(v['hi'])}°C "
                                   f"{v['cond']}")
                       for day, v in list(days.items())[:5]]
            rows = rows[:3] + fc_rows[:5]
            if fc_rows:
                voice += (" Agle din: " + ", ".join(
                    f"{k} {v}" for k, v in fc_rows[:3]) + ".")
        return {"voice": voice, "rows": rows[:8],
                "title": f"🌦️ {place.get('name', city)} weather"}
    except RuntimeError as e:
        return {"error": str(e)}
    except Exception as e:
        return {"error": f"weather fail: {type(e).__name__}"}
