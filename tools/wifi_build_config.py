import os

Import("env")
env.Append(CPPDEFINES=[
    ("PERCH_WIFI_SSID", env.StringifyMacro(os.environ.get("PERCH_WIFI_SSID", ""))),
    ("PERCH_WIFI_PASSWORD", env.StringifyMacro(os.environ.get("PERCH_WIFI_PASSWORD", ""))),
])
