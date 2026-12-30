"""Generate fact-bounded broadcast copy from current official NWS records."""

from datetime import date, datetime
import re

TARGET_WORDS = 110
TARGET_SECONDS = 50
EVENT_DATE = date(2026, 12, 31)

def _clean(value, limit=14):
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    words = text.split()
    return " ".join(words[:limit]).rstrip(" ,;:-")


def _word_count(text):
    return len(text.split())


def periods_for_event(periods):
    """Prefer NWS forecast periods beginning on the bulletin date."""
    parsed = []
    for period in periods:
        try:
            start = datetime.fromisoformat(
                period["startTime"].replace("Z", "+00:00")
            ).date()
            end = datetime.fromisoformat(
                period["endTime"].replace("Z", "+00:00")
            ).date()
        except (AttributeError, KeyError, ValueError):
            continue
        parsed.append((period, start, end))
    event_day = [period for period, start, _ in parsed if start == EVENT_DATE]
    if event_day:
        return event_day
    return [
        period for period, start, end in parsed
        if start <= EVENT_DATE <= end
    ]


def _select_forecast(weather_data, location_names):
    for name in location_names:
        location = weather_data.get("locations", {}).get(name, {})
        for period in periods_for_event(location.get("forecast", [])):
            summary = _clean(period.get("shortForecast"), 10)
            if summary:
                return name, summary
    return None, None


def _selected_alert_location(weather_data, alert, location_names):
    for name in location_names:
        for candidate in weather_data.get("locations", {}).get(name, {}).get(
            "alerts", []
        ):
            if candidate.get("id") and candidate.get("id") == alert.get("id"):
                return name
            if (
                candidate.get("event") == alert.get("event")
                and candidate.get("issued") == alert.get("issued")
                and candidate.get("expires") == alert.get("expires")
            ):
                return name
    return location_names[0]


def _broadcast_forecast(value):
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if not text:
        return None
    clauses = re.split(r"(?<=[.!?])\s+|,\s+", text)
    for clause in clauses:
        words = clause.split()
        if words and len(words) <= 8:
            return clause.rstrip(".!?") + "."
    return None


def _padding_for(remaining):
    phrases = (
        "Conditions can change quickly.",
        "Keep monitoring official NWS updates.",
        "Check trusted local updates.",
        "Stay weather aware.",
        "Thanks.",
        "Keep checking the latest official forecast.",
        "Follow local officials for updated guidance.",
        "Please keep checking official NWS updates.",
        "Stay alert for changing conditions.",
        "Keep monitoring local weather conditions.",
        "Watch official updates before traveling.",
        "Stay alert.",
    )
    word_counts = [len(phrase.split()) for phrase in phrases]

    def choose(total, start):
        if total == 0:
            return []
        candidates = []
        for index in range(start, len(phrases)):
            count = word_counts[index]
            if count <= total:
                rest = choose(total - count, index + 1)
                if rest is not None:
                    candidates.append([index, *rest])
        return min(candidates, key=len) if candidates else None

    chosen = choose(remaining, 0)
    if chosen is None:
        raise ValueError("Could not fit the script to the 50-second target.")
    return [phrases[index] for index in chosen]


def generate_script(weather_data, location_names, event_name):
    """Build a 110-word (50-second at 132 wpm) script with sourced claims only."""
    if not location_names:
        raise ValueError("Select at least one location before generating a script.")
    locations = weather_data.get("locations", {})
    successful_alert_checks = sum(
        name in locations and not locations[name].get("alerts_error")
        for name in location_names
    )
    returned_alerts = weather_data.get("alerts", [])
    active_alerts = [
        alert for alert in weather_data.get("alerts", [])
        if alert.get("verified_active")
    ]
    unverified_alerts = [
        alert for alert in returned_alerts if not alert.get("verified_active")
    ]
    forecast_location, forecast = _select_forecast(weather_data, location_names)
    place_list = " and ".join(_clean(name, 4) for name in location_names[:2])

    lead = (
        f"Here is StormX for {EVENT_DATE.strftime('%A, %B %d, %Y')}."
    )
    broadcast_forecast = _broadcast_forecast(forecast)
    if broadcast_forecast:
        forecast_line = (
            f"At {_clean(forecast_location, 4)}, NWS forecasts "
            f"{broadcast_forecast}"
        )
    else:
        forecast_line = (
            f"No December 31 NWS forecast period is available for {place_list}."
        )

    if active_alerts:
        alert = active_alerts[0]
        alert_location = _selected_alert_location(
            weather_data, alert, location_names
        )
        alert_line = (
            f"NWS lists a verified active {alert['severity']} "
            f"{_clean(alert['event'], 3)} affecting "
            f"{_clean(alert_location, 4)}. "
            f"Issued {alert['issued']}; expires {alert['expires']}."
        )
    elif unverified_alerts:
        alert_line = (
            f"NWS returned {len(unverified_alerts)} alert record(s) that "
            "could not be fully verified; check official details before "
            "describing their status."
        )
    elif successful_alert_checks == len(location_names):
        alert_line = (
            f"No alert records were returned for the selected points "
            "at this check; this is forecast guidance, not an active warning."
        )
    elif successful_alert_checks:
        alert_line = (
            "Some selected-point alert lookups failed; warning status is "
            "unconfirmed for all locations."
        )
    else:
        alert_line = (
            "The active-alert lookup is unavailable, so no warning status "
            "can be confirmed; treat this as outlook guidance only."
        )

    california_selected = any(
        locations.get(name, {}).get("state") == "CA" for name in location_names
    )
    travel_line = (
        "Sierra travelers: check Caltrans and current chain controls; delay "
        "travel if conditions worsen."
        if california_selected
        else "For local travel, check official road conditions and delay the "
        "trip if conditions worsen."
    )
    hook = "A dramatic map cannot tell you whether your road is safe."
    main_copy = (
        f"{hook} {lead} Event: {_clean(event_name, 5)}. "
        f"NWS forecast points checked: {place_list}. "
        f"{forecast_line} {alert_line} "
        "Heavy rain can cause flooding; never drive through water on a road. "
        f"{travel_line} "
        "Follow local officials, keep alerts on, and check the latest forecast."
    )
    closing = (
        "Tell us how conditions are changing in your city."
    )
    words = f"{main_copy} {closing}".split()
    if len(words) > TARGET_WORDS:
        raise ValueError(
            "Verified forecast or alert details are too long for a 50-second "
            "read; shorten the selected event and location list."
        )
    remaining = TARGET_WORDS - len(words)
    padding = _padding_for(remaining)
    body = " ".join([main_copy, *padding, closing]).strip()
    if _word_count(body) != TARGET_WORDS:
        raise ValueError("The generated script did not meet its word-count target.")
    return body


def script_word_count(script):
    return _word_count(script)
