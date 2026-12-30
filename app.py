
import streamlit as st
from datetime import datetime

st.set_page_config(
    page_title="StormX Weather Studio",
    page_icon="🌩️",
    layout="wide"
)

st.markdown("""
<style>
.stApp {
    background-color: #071321;
    color: white;
}
h1, h2, h3, p, label {
    color: white !important;
}
.stButton button {
    background: #0878c9;
    color: white;
    border-radius: 8px;
}
</style>
""", unsafe_allow_html=True)

st.title("🌩️ STORMX WEATHER STUDIO")
st.subheader("Professional Weather Intelligence")

st.divider()

st.header("🇺🇸 United States Weather Dashboard")

state = st.selectbox(
    "Select a US location",
    [
        "California",
        "Texas",
        "Florida",
        "New York",
        "Washington",
        "Oregon",
        "Colorado"
    ]
)

st.info(f"Selected region: {state}")

st.header("🎬 Video Production")

duration = st.selectbox(
    "Video duration",
    ["15 seconds", "30 seconds", "45 seconds", "60 seconds"]
)

format_type = st.selectbox(
    "Video format",
    ["Vertical 9:16", "Horizontal 16:9"]
)

if st.button("START WEATHER STUDIO"):
    st.success("StormX Studio is ready for production!")
    st.write("Location:", state)
    st.write("Duration:", duration)
    st.write("Format:", format_type)

st.divider()

st.caption(
    "STORMX | Weather Intelligence & Video Production"
)
st.caption(datetime.now().strftime("%Y-%m-%d %H:%M"))
