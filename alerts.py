
import requests
import streamlit as st

NWS_URL = "https://api.weather.gov/alerts/active"

HEADERS = {
    "User-Agent": "StormXWeatherStudio/1.0 (weather dashboard)",
    "Accept": "application/geo+json"
}


def get_active_alerts(state_code):
    try:
        response = requests.get(
            NWS_URL,
            params={"area": state_code.upper()},
            headers=HEADERS,
            timeout=20
        )
        response.raise_for_status()
        return response.json().get("features", [])
    except requests.RequestException:
        return None


def show_alerts(state_code):
    st.subheader("🚨 Official U.S. Weather Alerts")
    alerts = get_active_alerts(state_code)

    if alerts is None:
        st.error("Unable to retrieve official NWS alerts.")
        return

    if not alerts:
        st.success("No active NWS alerts for this state.")
        return

    st.warning(f"{len(alerts)} active alert(s) found")

    for alert in alerts:
        details = alert.get("properties", {})
        event = details.get("event", "Weather Alert")
        area = details.get("areaDesc", "Area unavailable")
        severity = details.get("severity", "Unknown")
        headline = details.get("headline", "")
        description = details.get("description", "")

        with st.expander(f"🚨 {event} — {severity}"):
            st.write("**Affected areas:**", area)
            st.write("**Headline:**", headline)
            st.write("**Details:**", description)
            st.write("**Starts:**", details.get("onset", "Unknown"))
            st.write("**Ends:**", details.get("ends", "Unknown"))
            st.caption("Source: National Weather Service (NWS)")
