"""
rescore_candidates.py
─────────────────────
Re-runs the AI resume evaluator (score.py) for every candidate that has a
PDF attachment in the database, then saves the formatted report to the
`candidate.notes` column so it appears in the OpenCATS "Misc. Notes" field.

Usage:
    python rescore_candidates.py              # score all candidates
    python rescore_candidates.py --id 11      # score a single candidate by ID
"""

import os
import sys
import logging
import traceback
import argparse

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)

# ── Paths ───────────────────────────────────────────────────────────────────
_THIS_DIR       = os.path.dirname(os.path.abspath(__file__))
_SCORE_DIR      = os.path.join(_THIS_DIR, "hiring-agent-main")
_ATTACH_BASE    = r"C:\xampp\htdocs\ats\attachments"

# ── DB config ───────────────────────────────────────────────────────────────
DB_CONFIG = {
    "host":     "localhost",
    "database": "ats",
    "user":     "atsadmin",
    "password": "admin123",
}


# ── Scoring helpers ──────────────────────────────────────────────────────────

def _ensure_score_path():
    if _SCORE_DIR not in sys.path:
        sys.path.insert(0, _SCORE_DIR)


def score_from_pdf(pdf_path: str, candidate_name: str) -> str:
    """
    Extract text from a PDF resume and run the AI evaluator.
    Returns the formatted plain-text report, or '' on failure.
    """
    _original_cwd = os.getcwd()
    try:
        os.chdir(_SCORE_DIR)
        _ensure_score_path()

        from pdf import PDFHandler
        from score import _evaluate_resume, format_evaluation_report

        logging.info(f"  Extracting text from: {pdf_path}")
        pdf_handler = PDFHandler()
        resume_data = pdf_handler.extract_json_from_pdf(pdf_path)
        if resume_data is None:
            logging.warning("  PDF extraction returned None — skipping.")
            return ""

        logging.info("  Running AI evaluation …")
        evaluation = _evaluate_resume(resume_data, None)
        if evaluation is None:
            logging.warning("  Evaluation returned None — skipping.")
            return ""

        report = format_evaluation_report(evaluation, candidate_name)
        logging.info(f"  Report generated ({len(report)} chars).")
        return report

    except Exception:
        logging.error("  Error during scoring:")
        logging.error(traceback.format_exc())
        return ""
    finally:
        os.chdir(_original_cwd)


# ── DB helpers ───────────────────────────────────────────────────────────────

def get_candidates(conn, candidate_id=None):
    """
    Return list of (candidate_id, first_name, last_name, directory_name, stored_filename)
    for candidates that have a resume attachment.
    """
    cur = conn.cursor()
    sql = """
        SELECT c.candidate_id,
               c.first_name,
               c.last_name,
               a.directory_name,
               a.stored_filename
        FROM   candidate c
        JOIN   attachment a
               ON  a.data_item_id = c.candidate_id
               AND a.resume = 1
               AND a.site_id = 1
    """
    params = ()
    if candidate_id:
        sql += " WHERE c.candidate_id = %s"
        params = (candidate_id,)
    sql += " ORDER BY c.candidate_id"
    cur.execute(sql, params)
    rows = cur.fetchall()
    cur.close()
    return rows


def save_notes(conn, candidate_id: int, notes: str):
    cur = conn.cursor()
    cur.execute(
        "UPDATE candidate SET notes = %s WHERE candidate_id = %s",
        (notes, candidate_id),
    )
    conn.commit()
    cur.close()


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Re-score candidates and save to Misc. Notes")
    parser.add_argument("--id", type=int, default=None,
                        help="Score only this candidate_id (default: all)")
    args = parser.parse_args()

    import mysql.connector
    conn = mysql.connector.connect(**DB_CONFIG)

    candidates = get_candidates(conn, args.id)
    if not candidates:
        logging.warning("No candidates with resume attachments found.")
        conn.close()
        return

    logging.info(f"Found {len(candidates)} candidate(s) to score.")

    for (cid, first, last, directory_name, stored_filename) in candidates:
        name = f"{first} {last}".strip() or f"Candidate#{cid}"
        logging.info(f"\n{'='*60}")
        logging.info(f"Scoring: [{cid}] {name}  (attachment: {stored_filename})")

        # Build absolute path: attachments/<directory_name>/<stored_filename>
        pdf_path = os.path.join(_ATTACH_BASE, (directory_name or "").rstrip("/\\"), stored_filename)
        if not os.path.exists(pdf_path):
            # Fallback: search recursively under attachments dir
            found = False
            for root, dirs, files in os.walk(_ATTACH_BASE):
                if stored_filename in files:
                    pdf_path = os.path.join(root, stored_filename)
                    found = True
                    break
            if not found:
                logging.warning(f"  PDF not found at {pdf_path} — skipping.")
                continue

        report = score_from_pdf(pdf_path, name)
        if report:
            save_notes(conn, cid, report)
            logging.info(f"  ✅ Notes saved for candidate ID {cid}.")
        else:
            logging.warning(f"  ⚠️  Empty report — notes NOT updated for candidate ID {cid}.")

    conn.close()
    logging.info("\nDone.")


if __name__ == "__main__":
    main()
