"""The online demo: everything except Live view and the webcam.  Run:  streamlit run cloud.py

Deploy this file to Streamlit Community Cloud. On the centre's own computer use  streamlit run app.py.
"""
import os

import streamlit as st

from meerkat import hosting

os.environ["MEERKAT_HOSTED"] = "1"
INLINE = os.environ.get("MEERKAT_INLINE_MEDIA") == "1"  # set on Vercel (Dockerfile.vercel)
if INLINE:
    hosting.inline_media()

page = st.navigation([
    st.Page("app.py", title="Clip review", default=True),
    st.Page("pages/1_Room_setup.py", title="Room setup"),
    st.Page("pages/3_End_of_day.py", title="End of day"),
])
st.sidebar.caption("**Online demo.** Use staged clips only, never real footage of children. Your uploads and "
                   "rooms are separate from other visitors' and are temporary. Live view needs the app running on "
                   "the centre's own computer.")
if INLINE:
    st.html(hosting.NAME_DOWNLOADS_JS, unsafe_allow_javascript=True)
page.run()
