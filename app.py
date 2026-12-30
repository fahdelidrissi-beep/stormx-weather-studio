
import streamlit as st
import requests

st.set_page_config(
    page_title="StormX Weather Studio",
    page_icon="🌩️",
    layout="wide"
)

st.markdown("""
<style>
.stApp {
    background: #071321;
    color: white;
}
h1, h2, h3, p {
    color: white;
}
</style>
""", unsafe_allow_html=True)

st.title("🌩️ STORMX WEATHER STUDIO")
st.caption("UNITED STATES | OFFICIAL WEATHER INTELLIGENCE")

CITIES = {
    "Los Angeles, California": (34.05, -118.24),
    "San Francisco, California": (37.77, -122.42),
    "San Diego, California": (32.72, -117.16),
    "Seattle, Washington": (47.61, -122.33),
    "Portland, Oregon": (45.52, -122.68),
    "Denver, Colorado": (39.74, -104.99),
    "Houston, Texas": (29.76, -95.37),
    "Dallas, Texas": (32.78, -96.80),
    "Miami, Florida": (25.76, -80.19),
    "Orlando, Florida": (28.54, -81.38),
    "New York, New York": (40.71, -74.01),
    "Chicago, Illinois": (41.88, -87.63),
    "Boston, Massachusetts": (42.36, -71.06),
    "Atlanta, Georgia": (33.75, -84.39)
}

HEADERS = {
    "User-Agent": "StormXWeatherStudio (weather dashboard)",
    "Accept": "application/geo+json"
}

@st.cache_data(ttl=600)
def get_weather(lat, lon):
    base = f"https://api.weather.gov/points/{lat},{lon}"

    response = requests.get(
        base, headers=HEADERS, timeout=20
    )
    response.raise_for_status()
    point = response.json()["properties"]

    forecast_url = point["forecast"]
    forecast_response = requests.get(
        forecast_url, headers=HEADERS, timeout=20
    )
    forecast_response.raise_for_status()

    alert_response = requests.get(
        "https://api.weather.gov/alerts/active",
        params={"point": f"{lat},{lon}"},
        headers=HEADERS,
        timeout=20
    )
    alert_response.raise_for_status()

    return (
        forecast_response.json()["properties"]["periods"],
        alert_response.json()["features"]
    )

city = st.selectbox(
    "SELECT US LOCATION",
    list(CITIES.keys())
)

lat, lon = CITIES[city]

st.divider()
st.subheader(f"📍 {city}")

if st.button("GET OFFICIAL WEATHER UPDATE"):
    st.cache_data.clear()

try:
    with st.spinner("Connecting to National Weather Service..."):
        periods, alerts = get_weather(lat, lon)

    st.success("Official NWS data retrieved")

    st.subheader("🚨 ACTIVE WEATHER ALERTS")

    if alerts:
        for alert in alerts:
            properties = alert["properties"]

            st.error(
                f"⚠️ {properties.get('event', 'Weather Alert')}"
            )
            st.write(
                properties.get(
                    "headline",
                    "See official alert details."
                )
            )
            st.caption(
                f"Severity: {properties.get('severity', 'Unknown')}"
            )
            st.write(
                properties.get(
                    "description",
                    "No additional description."
                )
            )
    else:
        st.info("No active NWS alerts returned for this location.")

    st.divider()
    st.subheader("🌦️ OFFICIAL FORECAST")

    for period in periods[:8]:
        with st.container(border=True):
            st.markdown(f"### {period['name']}")
            st.metric(
                "Temperature",
                f"{period['temperature']}°{period['temperatureUnit']}"
            )
            st.write(period["shortForecast"])
            st.write(f"Wind: {period['windSpeed']} {period['windDirection']}")

            st.caption(period.get("detailedForecast", ""))

except requests.RequestException as error:
    st.error("Unable to retrieve NWS weather data.")
    st.write(str(error))

st.divider()
st.caption("STORMX | Official weather information | NOAA / NWS")
