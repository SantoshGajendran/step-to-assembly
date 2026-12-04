"""Milestone X3 tests: second STEP assembly (no hardcode), single-step export timing, and UI polish."""

import tempfile
import time
from pathlib import Path
import cadquery as cq
import fitz
import requests
from playwright.sync_api import sync_playwright

OUT_SHOT = Path(
    r"C:\Users\Santosh G\.gemini\antigravity\brain\3f55c8e9-75fa-4655-b4b4-f1bc52d9cf29\scratch\x3_polish_and_modal.png"
)


def _generate_synthetic_step(step_path: Path) -> None:
    """Create a synthetic 3-part STEP assembly with arbitrary names/sizes in temp."""
    assy = cq.Assembly(name="SYNTH_FIXTURE_99")
    base = cq.Workplane("XY").box(120, 80, 12)
    plate = cq.Workplane("XY").box(90, 50, 8)
    cap = cq.Workplane("XY").cylinder(20, 15)
    assy.add(base, name="BASE_PLATE_A", loc=cq.Location((0, 0, 0)))
    assy.add(plate, name="MID_SHIM_B", loc=cq.Location((0, 0, 10)))
    assy.add(cap, name="TOP_CAP_C", loc=cq.Location((0, 0, 24)))
    assy.save(str(step_path))


def _wait_job(base: str, job_id: str, timeout_s: int = 120) -> dict:
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout_s:
        jd = requests.get(f"{base}/api/jobs/{job_id}", timeout=10).json()
        if jd["status"] in ("done", "error", "cancelled"):
            return jd
        time.sleep(0.3)
    raise TimeoutError(f"Job {job_id} timed out")


def test_second_model_and_perf() -> None:
    base = "http://127.0.0.1:8000"
    before_recent = requests.get(f"{base}/api/asmproj/recent", timeout=10).json()
    before_ids = {r["project_id"] for r in before_recent}

    # 1. Second STEP model (synthetic assembly) -> upload, configure, single-step export
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        step_file = tmp_dir / "SynthFixture99.step"
        _generate_synthetic_step(step_file)

        with step_file.open("rb") as f:
            up = requests.post(
                f"{base}/api/upload",
                files={"file": (step_file.name, f, "application/octet-stream")},
                timeout=30,
            ).json()
        jd_up = _wait_job(base, up["job_id"])
        assert jd_up["status"] == "done", jd_up.get("error")
        res2 = jd_up["result"]
        fh2 = res2["file_hash"]
        assert len(res2["steps"]) >= 1
        sid2 = res2["steps"][0]["step_id"]

        res2["steps"][0]["title"] = "Synthetic Step One"
        requests.put(
            f"{base}/api/project/{fh2}",
            json={
                "file_hash": fh2,
                "filename": res2["filename"],
                "steps": res2["steps"],
                "settings": res2["settings"],
            },
            timeout=10,
        ).raise_for_status()

        out_dir = tmp_dir / "out2"
        j2 = requests.post(
            f"{base}/api/export/{fh2}/steps-job",
            json={"output_dir": str(out_dir), "step_id": sid2},
            timeout=10,
        ).json()
        jd_exp2 = _wait_job(base, j2["job_id"])
        assert jd_exp2["status"] == "done", jd_exp2.get("error")
        doc = fitz.open(jd_exp2["export_info"]["pdf_path"])
        assert doc.page_count == 1
        assert "Synthetic Step One" in doc[0].get_text()
        doc.close()
        print(
            f"SECOND MODEL PASSED: {step_file.name}, elapsed={jd_exp2['export_info']['elapsed_ms']}ms"
        )

        # 2. Performance benchmark on MD3400-1-V2 (cold vs cached) + earlier pdf-job check
        imp = requests.post(f"{base}/api/import-sample", timeout=30).json()
        jd_md = _wait_job(base, imp["job_id"])
        assert jd_md["status"] == "done"
        md_res = jd_md["result"]
        md_fh = md_res["file_hash"]
        md_sid = md_res["steps"][0]["step_id"]

        md_out = tmp_dir / "md_out"
        j_cold = requests.post(
            f"{base}/api/export/{md_fh}/steps-job",
            json={"output_dir": str(md_out), "step_id": md_sid},
            timeout=10,
        ).json()
        jd_cold = _wait_job(base, j_cold["job_id"])
        cold_ms = jd_cold["export_info"]["elapsed_ms"]

        j_cached = requests.post(
            f"{base}/api/export/{md_fh}/steps-job",
            json={"output_dir": str(md_out), "step_id": md_sid},
            timeout=10,
        ).json()
        jd_cached = _wait_job(base, j_cached["job_id"])
        cached_ms = jd_cached["export_info"]["elapsed_ms"]
        assert jd_cached["export_info"]["step_results"][0]["cached"] is True
        print(f"BENCHMARK MD3400-1-V2: cold={cold_ms}ms, cached={cached_ms}ms")

        # Earlier pdf-job endpoint compatibility
        j_old = requests.post(
            f"{base}/api/export/{md_fh}/pdf-job",
            json={"output_dir": str(md_out), "step_number": 1, "filename": "legacy_s1.pdf"},
            timeout=10,
        ).json()
        jd_old = _wait_job(base, j_old["job_id"])
        assert jd_old["status"] == "done"
        assert (md_out / "legacy_s1.pdf").exists()
        print("LEGACY PDF-JOB PASSED")

    # 3. UI polish screenshot (verify modal cleanly above 3D Html labels)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto(f"{base}/?autoload=1", wait_until="networkidle")
        page.wait_for_selector("button:has-text('S1')", timeout=60000)
        page.get_by_role("button", name="S1", exact=True).click()
        page.locator("[data-testid='step-settings-panel']").wait_for(state="visible", timeout=10000)
        page.keyboard.press("Control+e")
        page.wait_for_selector("text=Sheet Preview", timeout=10000)
        page.wait_for_selector("img[alt='Sheet preview']", timeout=30000)
        OUT_SHOT.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(OUT_SHOT))
        print("X3 SCREENSHOT SAVED:", OUT_SHOT)
        browser.close()

    after_recent = requests.get(f"{base}/api/asmproj/recent", timeout=10).json()
    after_ids = {r["project_id"] for r in after_recent}
    assert after_ids == before_ids, f"Recent list changed: {after_ids ^ before_ids}"
    print("X3 REGRESSION & ISOLATION PASSED")


if __name__ == "__main__":
    test_second_model_and_perf()
