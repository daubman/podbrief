import re
import httpx


def _geocode_zip(zipcode):
    """Resolve US zip code to lat/lon using zippopotam.us (free, no key)."""
    try:
        resp = httpx.get(f"https://api.zippopotam.us/us/{zipcode}", timeout=10)
        if resp.status_code != 200:
            return None
        data = resp.json()
        place = data.get("places", [{}])[0]
        return {
            "lat": float(place["latitude"]),
            "lon": float(place["longitude"]),
            "name": place.get("place name", zipcode),
            "admin1": place.get("state", ""),
        }
    except Exception:
        return None


def _geocode(location):
    # Try US zip code first (5 digits, optionally with -XXXX)
    if re.match(r'^\d{5}(-\d{4})?$', location.strip()):
        result = _geocode_zip(location.strip()[:5])
        if result:
            return result

    resp = httpx.get(
        "https://geocoding-api.open-meteo.com/v1/search",
        params={"name": location, "count": 1, "language": "en", "format": "json"},
        timeout=10,
    )
    data = resp.json()
    results = data.get("results", [])
    if not results:
        return None
    r = results[0]
    return {
        "lat": r["latitude"],
        "lon": r["longitude"],
        "name": r.get("name", location),
        "admin1": r.get("admin1", ""),
    }


def get_weather_brief(location, current_hour=None):
    try:
        geo = _geocode(location)
        if not geo:
            return None

        resp = httpx.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": geo["lat"],
                "longitude": geo["lon"],
                "hourly": "temperature_2m,precipitation_probability,weathercode,uv_index",
                "daily": "sunrise,sunset",
                "temperature_unit": "fahrenheit",
                "timezone": "auto",
                "forecast_days": 1,
            },
            timeout=10,
        )
        data = resp.json()
        hourly = data.get("hourly", {})
        daily = data.get("daily", {})

        if not hourly.get("temperature_2m"):
            return None

        temps = hourly["temperature_2m"]
        precip = hourly.get("precipitation_probability", [0] * 24)
        codes = hourly.get("weathercode", [0] * 24)
        uv = hourly.get("uv_index", [0] * 24)

        def _period_summary(start_h, end_h, label):
            t = temps[start_h:end_h]
            p = precip[start_h:end_h]
            c = codes[start_h:end_h]
            u = uv[start_h:end_h]

            hi = round(max(t)) if t else 0
            lo = round(min(t)) if t else 0
            max_precip = max(p) if p else 0
            max_uv = max(u) if u else 0
            main_code = max(set(c), key=c.count) if c else 0

            return {
                "label": label,
                "high": hi,
                "low": lo,
                "precip": max_precip,
                "uv": max_uv,
                "code": main_code,
            }

        morning = _period_summary(6, 12, "morning")
        afternoon = _period_summary(12, 18, "afternoon")
        evening = _period_summary(18, 23, "evening")

        # Filter to relevant periods based on current hour
        if current_hour is not None:
            if current_hour >= 18:
                # Evening: show tonight only (tomorrow morning needs a 2-day forecast)
                periods = [evening]
            elif current_hour >= 12:
                # Afternoon: show afternoon and evening
                periods = [afternoon, evening]
            else:
                # Morning: show all three
                periods = [morning, afternoon, evening]
        else:
            periods = [morning, afternoon, evening]

        conditions = {
            0: "clear", 1: "mainly clear", 2: "partly cloudy", 3: "overcast",
            45: "foggy", 48: "foggy", 51: "light drizzle", 53: "drizzle",
            55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
            71: "light snow", 73: "snow", 75: "heavy snow",
            80: "rain showers", 81: "showers", 82: "heavy showers",
            85: "snow showers", 86: "heavy snow showers",
            95: "thunderstorms", 96: "thunderstorms with hail", 99: "severe thunderstorms",
        }

        location_name = geo["name"]
        if geo.get("admin1"):
            location_name += ", " + geo["admin1"]

        def _uv_label(uv_val):
            if uv_val >= 8:
                return "very high UV, sunscreen strongly recommended"
            if uv_val >= 6:
                return "high UV, sunscreen recommended"
            if uv_val >= 3:
                return "moderate UV"
            return None

        parts = [f"Weather for {location_name}:"]

        for period in periods:
            cond = conditions.get(period["code"], "mixed")
            temp_str = f"{period['high']} degrees" if period["high"] == period["low"] else f"{period['low']} to {period['high']} degrees"
            line = f"{period['label'].capitalize()}: {cond}, {temp_str}."

            if period["precip"] > 50:
                line += f" {period['precip']}% chance of rain."
            elif period["precip"] > 20:
                line += f" {period['precip']}% chance of rain."

            uv_note = _uv_label(period["uv"])
            if uv_note and period["label"] in ("morning", "afternoon"):
                line += f" {uv_note.capitalize()}."

            parts.append(line)

        sunrise = daily.get("sunrise", [""])[0]
        sunset = daily.get("sunset", [""])[0]
        if sunrise and sunset:
            sr_time = sunrise.split("T")[1][:5] if "T" in sunrise else ""
            ss_time = sunset.split("T")[1][:5] if "T" in sunset else ""
            if sr_time and ss_time:
                sr_h, sr_m = int(sr_time.split(":")[0]), int(sr_time.split(":")[1])
                ss_h, ss_m = int(ss_time.split(":")[0]), int(ss_time.split(":")[1])
                from pipeline.tts_format import format_weather_time
                sr_display_h = sr_h if sr_h <= 12 else sr_h - 12
                ss_display_h = ss_h - 12 if ss_h > 12 else ss_h
                sr_str = format_weather_time(sr_display_h, sr_m, "AM")
                ss_str = format_weather_time(ss_display_h, ss_m, "PM")
                parts.append(f"Sunrise at {sr_str}, sunset at {ss_str}.")

        # For evening, add tomorrow morning forecast
        if current_hour is not None and current_hour >= 18:
            try:
                resp2 = httpx.get(
                    "https://api.open-meteo.com/v1/forecast",
                    params={
                        "latitude": geo["lat"],
                        "longitude": geo["lon"],
                        "hourly": "temperature_2m,precipitation_probability,weathercode",
                        "temperature_unit": "fahrenheit",
                        "timezone": "auto",
                        "forecast_days": 2,
                    },
                    timeout=10,
                )
                data2 = resp2.json()
                h2 = data2.get("hourly", {})
                if h2.get("temperature_2m") and len(h2["temperature_2m"]) >= 36:
                    tm_temps = h2["temperature_2m"][30:36]
                    tm_precip = h2.get("precipitation_probability", [0]*48)[30:36]
                    tm_codes = h2.get("weathercode", [0]*48)[30:36]
                    tm_high = round(max(tm_temps))
                    tm_low = round(min(tm_temps))
                    tm_precip_max = max(tm_precip) if tm_precip else 0
                    tm_code = max(set(tm_codes), key=tm_codes.count) if tm_codes else 0
                    tm_cond = conditions.get(tm_code, "mixed")
                    tm_line = f"Tomorrow morning: {tm_cond}, {tm_low} to {tm_high} degrees."
                    if tm_precip_max > 20:
                        tm_line += f" {tm_precip_max}% chance of rain."
                    parts.append(tm_line)
            except Exception:
                pass

        return " ".join(parts)

    except Exception as e:
        print(f"Weather fetch error: {e}")
        return None
