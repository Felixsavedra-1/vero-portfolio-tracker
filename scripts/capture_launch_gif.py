"""
Capture the README launch button: the dashboard's own allocation ring in one grey, turning.
Usage: python scripts/capture_launch_gif.py
Output: docs/launch.gif (dark pages), docs/launch-light.gif (light pages)

GIF pixels are either solid or clear, so soft edges are blended into the page colour behind them.
Every motion repeats a whole number of times, so the loop has no seam.
Requires Playwright and gifski.
"""

import base64
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from generate_preview import GENERATED  # noqa: E402  (also makes vero skip personal settings)
from vero import dashboard  # noqa: E402
from vero.demo import demo_closes, demo_payload  # noqa: E402

DOCS   = Path(__file__).resolve().parents[1] / "docs"
FPS    = 15
FRAMES = 6 * FPS
SIZE   = 256   # shown at 120, so sharp on high-density screens
ANCHOR = "  // Boot timeline (seconds from first frame)"
HOOK   = ("  if (containerId === 'chart-portfolio') window._ring = {scene, camera, renderer, coreGroup, bezel, "
          "parts: [groupA, bezel, groupB, groupC, coreGroup], groupA, groupB, groupC, gyros};\n")

GREY   = "#8C8C93"   # the grey of the GitHub profile banner

THEMES = {
    "launch.gif":       {"page": [13, 17, 23],    "glow": 0.32, "key": 1.05},
    "launch-light.gif": {"page": [255, 255, 255], "glow": 0.26, "key": 0.95},
}

SETUP = """async ([theme, S, GREY]) => {
  const {scene, camera, renderer, parts, groupB, groupC, coreGroup, gyros} = window._ring;
  const nextFrame = window.requestAnimationFrame.bind(window);
  window.requestAnimationFrame = () => 0;
  await new Promise(done => nextFrame(done));   // the dashboard's last queued frame still edits its materials
  gyros.forEach(g => { g.visible = false; });
  const spin = new THREE.Group();   // upright, as on the dashboard, turning about the vertical
  // Keep only the solid parts: glows cannot survive a hard-edged cutout, and the page lights are tinted.
  scene.children.slice().forEach(o => {
    if (parts.includes(o)) { o.scale.setScalar(1); spin.add(o); } else o.visible = false;
  });
  scene.add(spin);
  const metal = new THREE.MeshStandardMaterial({
    color: GREY, emissive: GREY, emissiveIntensity: theme.glow,   // the glow keeps shaded faces grey, not black
    metalness: 0.35, roughness: 0.45, envMapIntensity: 0.2, toneMapped: false,
  });
  spin.traverse(o => { if (o.isMesh) o.material = metal; else if (o.isLine) o.visible = false; });
  const [core, shell] = coreGroup.children;
  shell.visible = false; core.scale.setScalar(1.4);

  const light = (power, x, y, z) => {
    const l = new THREE.DirectionalLight(0xffffff, power); l.position.set(x, y, z); scene.add(l);
  };
  light(theme.key, -4, 6, 7); light(0.35, 6, -2, 4);
  renderer.setPixelRatio(1); renderer.setSize(3 * S, 3 * S, false); renderer.setClearColor(0, 0);
  camera.aspect = 1; camera.fov = 20; camera.position.set(0, 1.6, 10.3);
  camera.lookAt(0, 0, 0); camera.updateProjectionMatrix();

  const out = document.createElement('canvas'), ctx = out.getContext('2d', {willReadFrequently: true});
  out.width = out.height = S; ctx.imageSmoothingQuality = 'high';
  const TAU = 2 * Math.PI;
  window._pose = t => {
    spin.rotation.y = TAU * t - 0.3 * Math.sin(2 * TAU * t);   // lingers face-on, passes edge-on quickly
    groupB.rotation.z = TAU * t / 4;    // the tick pattern repeats eight times, the inner ring twelve
    groupC.rotation.z = -TAU * t / 3;
    ctx.clearRect(0, 0, S, S); renderer.render(scene, camera);
    ctx.drawImage(renderer.domElement, 0, 0, S, S);
    const image = ctx.getImageData(0, 0, S, S), px = image.data;
    for (let i = 0; i < px.length; i += 4) {
      const a = px[i + 3] / 255;
      for (let c = 0; c < 3; c++) px[i + c] = px[i + c] * a + theme.page[c] * (1 - a);
      px[i + 3] = a > 0.1 ? 255 : 0;
    }
    ctx.putImageData(image, 0, 0);
    return out.toDataURL('image/png').split(',')[1];
  };
}"""


def capture(name: str) -> None:
    with sync_playwright() as p, tempfile.TemporaryDirectory(prefix="launchgif_") as tmp:
        page_file = dashboard.build_html(demo_payload(demo_closes(GENERATED.date()), GENERATED), Path(tmp) / "ring.html")
        text = page_file.read_text(encoding="utf-8")
        if text.count(ANCHOR) != 1:
            raise RuntimeError("build3DRing changed: update ANCHOR in this script.")
        page_file.write_text(text.replace(ANCHOR, HOOK + ANCHOR), encoding="utf-8")

        browser = p.chromium.launch(args=["--use-gl=angle", "--ignore-gpu-blocklist"])
        page = browser.new_page(reduced_motion="reduce")   # skips the boot animation
        page.goto(page_file.as_uri())
        page.wait_for_function("window._ring")
        page.evaluate(SETUP, [THEMES[name], SIZE, GREY])
        for i in range(FRAMES):
            png = page.evaluate("t => _pose(t)", i / FRAMES)
            (Path(tmp) / f"f{i:04d}.png").write_bytes(base64.b64decode(png))
        browser.close()
        frames = sorted(str(f) for f in Path(tmp).glob("f*.png"))
        subprocess.run(["gifski", "--fps", str(FPS), "--width", str(SIZE), "--quality", "85",
                        "-o", str(DOCS / name), *frames], check=True, capture_output=True)
    print(f"{DOCS / name}  ({(DOCS / name).stat().st_size // 1024} KB)")


if __name__ == "__main__":
    with ThreadPoolExecutor() as pool:
        list(pool.map(capture, THEMES))
