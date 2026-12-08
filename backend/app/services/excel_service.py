import os
import uuid
import asyncio
import shutil
import time
from pathlib import Path
from typing import List
from io import BytesIO

import pandas as pd

from processing.main import excel_transform
from processing.mpr import MPR_REPORT

# Maps API report_type_id → processing constant string
REPORT_TYPE_MAP = {
    "labour_report": "Labour Report",
    "material_report": "Material Reconciliation Report",
    "activity_costing_report": "Activity Wise Costing Report",
    "all_reports": "All of the above",
    "multiple_cost_reports": "Multiple Projects - Cost Reports",
    "theoretical_consumption_report": "Theoretical Consumption Report",
    "fund_report": "Fund Report",
    "bill_master_report": "Bill Master Report",
    "monthly_projectwise_labour_report": "Monthly Projectwise Labour Report",
}

# Report types whose input files are read raw (header=None) so the processing
# function can locate the header row itself (e.g. SRN exports with a preamble).
RAW_READ_OPTIONS = {"Bill Master Report", "Monthly Projectwise Labour Report"}

JOB_TTL_SECONDS = 3600  # 1 hour

TEMP_BASE = Path(__file__).parent.parent.parent / "temp"

# In-memory job registry: {job_id: {"files": {file_id: path}, "created_at": timestamp}}
_job_registry: dict[str, dict] = {}


def _evict_expired_jobs() -> None:
    now = time.time()
    expired = [jid for jid, meta in _job_registry.items() if now - meta["created_at"] > JOB_TTL_SECONDS]
    for jid in expired:
        job_output_dir = TEMP_BASE / "outputs" / jid
        if job_output_dir.exists():
            shutil.rmtree(job_output_dir, ignore_errors=True)
        del _job_registry[jid]


def get_report_label(filename: str) -> str:
    name = Path(filename).stem.lower()
    if name.startswith("mpr_"):
        return MPR_REPORT
    if "labour" in name:
        return "Labour Costing Report"
    if "material" in name:
        return "Material Reconciliation Report"
    if "activity" in name:
        return "Activity Wise Costing Report"
    if "theoretical" in name:
        return "Theoretical Consumption Report"
    if "fund" in name:
        return "Fund Report"
    if "bill_master" in name:
        return "Bill Master Report"
    if "monthly_projectwise" in name:
        return "Monthly Projectwise Labour Report"
    return "Report"


async def generate_report(
    report_type_id: str,
    file_bytes_list: List[tuple[str, bytes]],
) -> tuple[str, list[dict]]:
    """
    Accepts list of (original_filename, bytes) tuples.
    Returns (job_id, list of output file info dicts).
    """
    transform_option = REPORT_TYPE_MAP.get(report_type_id)
    if not transform_option:
        raise ValueError(f"Unknown report type: {report_type_id}")

    job_id, job_output_dir = new_job()

    # Run the CPU-bound Excel processing in a thread pool
    try:
        output_paths = await asyncio.to_thread(
            _run_transform, file_bytes_list, transform_option, str(job_output_dir)
        )
    except Exception:
        discard_job(job_id)
        raise

    return job_id, register_outputs(job_id, output_paths)


def new_job() -> tuple[str, Path]:
    """A job id and its (new, empty) output folder."""
    job_id = str(uuid.uuid4())
    job_output_dir = TEMP_BASE / "outputs" / job_id
    job_output_dir.mkdir(parents=True, exist_ok=True)
    return job_id, job_output_dir


def discard_job(job_id: str) -> None:
    shutil.rmtree(TEMP_BASE / "outputs" / job_id, ignore_errors=True)


def register_outputs(job_id: str, output_paths: List[str]) -> list[dict]:
    """Make a job's files downloadable for JOB_TTL_SECONDS. Returns their output file infos."""
    _evict_expired_jobs()

    file_registry: dict[str, str] = {}
    output_file_infos = []

    for path in output_paths:
        file_id = str(uuid.uuid4())
        file_registry[file_id] = path
        size = os.path.getsize(path)
        filename = os.path.basename(path)
        output_file_infos.append({
            "file_id": file_id,
            "filename": filename,
            "download_url": f"/api/reports/download/{file_id}",
            "size_bytes": size,
            "report_label": get_report_label(filename),
        })

    _job_registry[job_id] = {"files": file_registry, "created_at": time.time()}
    return output_file_infos


def _run_transform(
    file_bytes_list: List[tuple[str, bytes]],
    transform_option: str,
    output_dir: str,
) -> List[str]:
    """Synchronous: reads bytes → DataFrames, runs excel_transform, returns output paths."""
    df_list = []
    for filename, content in file_bytes_list:
        buf = BytesIO(content)
        if transform_option in RAW_READ_OPTIONS:
            df = pd.read_excel(buf, header=None)
        else:
            df = pd.read_excel(buf, skiprows=1)
        df_list.append(df)

    return excel_transform(df_list, transform_option, output_dir)


def get_file_path(file_id: str) -> str | None:
    """Look up an output file path by file_id across all jobs."""
    for meta in _job_registry.values():
        if file_id in meta["files"]:
            path = meta["files"][file_id]
            return path if os.path.exists(path) else None
    return None


def cleanup_job(job_id: str) -> bool:
    if job_id not in _job_registry:
        return False
    job_output_dir = TEMP_BASE / "outputs" / job_id
    if job_output_dir.exists():
        shutil.rmtree(job_output_dir, ignore_errors=True)
    del _job_registry[job_id]
    return True
