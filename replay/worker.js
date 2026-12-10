/* Runs the replay's zone logic (py/engine.py + py/meerkat/) in the browser with Pyodide, off the main thread.
   Used only after a visitor edits zones, tags someone or picks another clip for a room: the saved rooms are
   worked out beforehand by replay/build.py. Nothing leaves the browser. */
const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.27.7/full/";
const MODULES = ["__init__", "analyze", "behaviour", "config", "live", "live_session", "live_ui", "privacy", "render",
  "rooms", "wrist", "zone_events"];

let ready = null;
async function load() {
  importScripts(`${PYODIDE}pyodide.js`);
  const py = await loadPyodide({ indexURL: PYODIDE });
  await py.loadPackage("numpy");
  py.FS.mkdirTree("/app/meerkat");
  const files = ["engine.py", ...MODULES.map((m) => `meerkat/${m}.py`)];
  await Promise.all(files.map(async (f) => {
    const r = await fetch(`py/${f}`, { cache: "no-cache" });
    if (!r.ok) throw new Error(`py/${f}: ${r.status}`);
    py.FS.writeFile(`/app/${f}`, await r.text());
  }));
  py.runPython(`
import sys, json
sys.path.insert(0, "/app")
import engine
clips = {}
def call(fn, arg):
    a = json.loads(arg)
    if fn == "compute":
        if "data" in a:
            clips[a["clip"]] = a["data"]
        return json.dumps(engine.compute(clips[a["clip"]], a["room"], a["tags"], a["behaviour"]))
    if fn == "check":
        return json.dumps(engine.zone_check(a["zones"]))
    return json.dumps(engine.idle(a["room"]))
`);
  return py.globals.get("call");
}

onmessage = async (e) => {
  const { id, fn, arg } = e.data;
  try {
    ready = ready || load();
    const call = await ready;
    postMessage({ id, ok: true, out: fn === "load" ? null : JSON.parse(call(fn, JSON.stringify(arg))) });
  } catch (err) {
    if (fn === "load") ready = null;
    postMessage({ id, ok: false, error: String(err.message || err).trim().split("\n").pop() });
  }
};
