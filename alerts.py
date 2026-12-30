
"""NWS access and display helpers for the StormX dashboard and production studio."""

from datetime import datetime, timezone

import requests

NWS_URL = "https://api.weather.gov"
WPC_URLS = {
    "Excessive Rainfall Outlook": "https://www.wpc.ncep.noaa.gov/qpf/ero.php?day=1",
    "Winter Weather Forecasts": "https://www.wpc.ncep.noaa.gov/wwd/winter_wx.shtml",
    "WPC homepage": "https://www.wpc.ncep.noaa.gov/",
}
HEADERS = {
    "User-Agent": "StormXWeatherStudio/1.0 (official weather production)",
    "Accept": "application/geo+json",
}
REQUEST_TIMEOUT = 20

CITIES = {
    "Los Angeles, California": (34.05, -118.24, "CA"),
    "San Francisco, California": (37.77, -122.42, "CA"),
    "San Diego, California": (32.72, -117.16, "CA"),
    "Sacramento, California": (38.58, -121.49, "CA"),
    "Redding, California": (40.59, -122.39, "CA"),
    "South Lake Tahoe, California": (38.94, -119.98, "CA"),
    "Truckee, California": (39.33, -120.18, "CA"),
    "Seattle, Washington": (47.61, -122.33, "WA"),
    "Portland, Oregon": (45.52, -122.68, "OR"),
    "Medford, Oregon": (42.33, -122.87, "OR"),
    "Reno, Nevada": (39.53, -119.81, "NV"),
    "Denver, Colorado": (39.74, -104.99, "CO"),
    "Houston, Texas": (29.76, -95.37, "TX"),
    "Dallas, Texas": (32.78, -96.80, "TX"),
    "Miami, Florida": (25.76, -80.19, "FL"),
    "Orlando, Florida": (28.54, -81.38, "FL"),
    "New York, New York": (40.71, -74.01, "NY"),
    "Chicago, Illinois": (41.88, -87.63, "IL"),
    "Boston, Massachusetts": (42.36, -71.06, "MA"),
    "Atlanta, Georgia": (33.75, -84.39, "GA"),
}


class NWSDataError(RuntimeError):
    """Raised when official NWS data cannot be retrieved or interpreted."""


def _parse_time(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def verify_alert(properties, now=None):
    """Return alert metadata and whether it is a current, verifiable NWS alert."""
    if not isinstance(properties, dict):
        return {
            "event": "Weather Alert",
            "area": "Area unavailable",
            "severity": "Unknown",
            "status": "Unknown",
            "message_type": "Unknown",
            "issued": None,
            "expires": None,
            "headline": "",
            "description": "",
            "verified_active": False,
            "verification_notes": ["alert properties are missing or invalid"],
        }
    now = now or datetime.now(timezone.utc)
    expires = _parse_time(properties.get("expires") or properties.get("ends"))
    sent = _parse_time(properties.get("sent"))
    status = properties.get("status")
    severity = properties.get("severity")
    area = properties.get("areaDesc")
    event = properties.get("event")
    issues = []
    if not event:
        issues.append("event missing")
    if not area:
        issues.append("affected area missing")
    if not severity or severity == "Unknown":
        issues.append("severity missing")
    if not sent:
        issues.append("issue time missing or invalid")
    if not expires:
        issues.append("expiration time missing or invalid")
    if sent and sent > now:
        issues.append("issue time is in the future")
    if status != "Actual":
        issues.append("official status is not Actual")
    if properties.get("messageType") == "Cancel":
        issues.append("alert is cancelled")
    if expires and expires <= now:
        issues.append("alert has expired")
    return {
        "event": event or "Weather Alert",
        "area": area or "Area unavailable",
        "severity": severity or "Unknown",
        "status": status or "Unknown",
        "message_type": properties.get("messageType") or "Unknown",
        "issued": properties.get("sent"),
        "expires": properties.get("expires") or properties.get("ends"),
        "headline": properties.get("headline") or "",
        "description": properties.get("description") or "",
        "verified_active": not issues,
        "verification_notes": issues,
    }


def _get_json(url, params=None):
    response = requests.get(
        url,
        params=params,
        headers=HEADERS,
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    return response.json()


def _fetch_point_alerts(lat, lon):
    data = _get_json(
        f"{NWS_URL}/alerts/active",
        params={"point": f"{lat},{lon}"},
    )
    records = []
    for feature in data.get("features", []):
        properties = feature.get("properties", {})
        records.append({
            "id": feature.get("id") or properties.get("id"),
            **verify_alert(properties),
        })
    return records


def fetch_official_weather(location_names):
    """Fetch point forecasts and active alerts for selected city coordinates.

    Individual location failures are retained in the result instead of being
    represented as clear weather or an empty-alert response.
    """
    locations = {}
    all_alerts = {}
    for name in location_names:
        if name not in CITIES:
            raise ValueError(f"Unsupported NWS location: {name}")
        lat, lon, state = CITIES[name]
        location = {
            "state": state,
            "latitude": lat,
            "longitude": lon,
            "forecast": [],
            "forecast_url": None,
            "alerts": [],
            "forecast_error": None,
            "alerts_error": None,
        }
        try:
            point = _get_json(f"{NWS_URL}/points/{lat},{lon}")
            forecast_url = point.get("properties", {}).get("forecast")
            if not forecast_url:
                raise NWSDataError("NWS did not provide a forecast URL for this point.")
            forecast_data = _get_json(forecast_url)
            location["forecast"] = (
                forecast_data.get("properties", {}).get("periods", [])
            )
            location["forecast_url"] = forecast_url
            if not location["forecast"]:
                location["forecast_error"] = "NWS returned no forecast periods."
        except (
            requests.RequestException,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            NWSDataError,
        ) as error:
            location["forecast_error"] = str(error)

        try:
            location["alerts"] = _fetch_point_alerts(lat, lon)
            for alert in location["alerts"]:
                key = alert.get("id") or (
                    alert["event"], alert["area"], alert["issued"]
                )
                all_alerts.setdefault(key, alert)
        except (
            requests.RequestException,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
        ) as error:
            location["alerts_error"] = str(error)
        locations[name] = location

    if not locations:
        raise NWSDataError("Select at least one location before fetching NWS data.")
    if all(
        location["forecast_error"] and location["alerts_error"]
        for location in locations.values()
    ):
        raise NWSDataError(
            "NWS data could not be retrieved for any selected location. "
            "Check the connection and try again."
        )
    return {
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "locations": locations,
        "alerts": list(all_alerts.values()),
    }


def get_active_alerts(state_code):
    """Preserve the original dashboard helper's list-or-None contract."""
    try:
        data = _get_json(
            f"{NWS_URL}/alerts/active",
            params={"area": state_code.upper()},
        )
        return data.get("features", [])
    except (requests.RequestException, ValueError):
        return None


def show_alerts(state_code):
    """Render the existing dashboard's state-level alert list."""
    import streamlit as st

    st.subheader("🚨 Official U.S. Weather Alerts")
    alerts = get_active_alerts(state_code)
    if alerts is None:
        st.error("Unable to retrieve official NWS alerts.")
        return
    if not alerts:
        st.success("No active NWS alerts for this state.")
        return

    st.warning(f"{len(alerts)} active alert(s) returned by NWS")
    for alert in alerts:
        details = alert.get("properties", {})
        record = verify_alert(details)
        with st.expander(f"🚨 {record['event']} — {record['severity']}"):
            st.write("**Affected areas:**", record["area"])
            st.write("**Headline:**", record["headline"] or "Not provided")
            st.write("**Details:**", record["description"] or "Not provided")
            st.write("**Official status:**", record["status"])
            st.write("**Issued:**", record["issued"] or "Not provided")
            st.write("**Expires:**", record["expires"] or "Not provided")
            if not record["verified_active"]:
                st.warning(
                    "This returned record did not pass the active-alert "
                    "verification checks: "
                    + ", ".join(record["verification_notes"])
                )
            st.caption("Source: National Weather Service (NWS)")
