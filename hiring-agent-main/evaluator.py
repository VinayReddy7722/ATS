from typing import Dict, List, Optional, Tuple, Any
from pydantic import BaseModel, Field, field_validator
from models import JSONResume, EvaluationData
from llm_utils import initialize_llm_provider, extract_json_from_response
import logging
import json
import re

MAX_BONUS_POINTS = 20
MIN_FINAL_SCORE = -20
MAX_FINAL_SCORE = 120

from prompt import (
    DEFAULT_MODEL,
    MODEL_PARAMETERS,
    MODEL_PROVIDER_MAPPING,
    GEMINI_API_KEY,
)
from prompts.template_manager import TemplateManager

logger = logging.getLogger(__name__)


class ResumeEvaluator:
    def __init__(self, model_name: str = DEFAULT_MODEL, model_params: dict = None):
        if not model_name:
            raise ValueError("Model name cannot be empty")

        self.model_name = model_name
        self.model_params = model_params or MODEL_PARAMETERS.get(
            model_name, {"temperature": 0.5, "top_p": 0.9}
        )
        self.template_manager = TemplateManager()
        self._initialize_llm_provider()

    def _initialize_llm_provider(self):
        """Initialize the appropriate LLM provider based on the model."""
        self.provider = initialize_llm_provider(self.model_name)

    def _load_evaluation_prompt(self, resume_text: str) -> str:
        criteria_template = self.template_manager.render_template(
            "resume_evaluation_criteria", text_content=resume_text
        )
        if criteria_template is None:
            raise ValueError("Failed to load resume evaluation criteria template")
        return criteria_template

    def _sanitize_bonus_points(
        self, evaluation_dict: dict, resume_text: str
    ) -> dict:
        """
        Post-process the LLM's bonus_points to remove hallucinated claims.
        Any bonus awarded for programs/roles that are NOT literally present in
        the resume text is stripped out and the total is recalculated.
        """
        GUARDED_BONUSES = [
            # (keyword_to_look_for_in_resume, label_fragments_used_in_breakdown, points_to_subtract)
            (
                ["google summer of code", "gsoc"],
                ["gsoc", "google summer of code"],
                5,
            ),
            (
                ["girl script summer of code"],
                ["girl script"],
                3,
            ),
            (
                ["co-founder", "cofounder", "co founder"],
                ["co-founder", "cofounder"],
                5,
            ),
        ]

        resume_lower = resume_text.lower()
        bp = evaluation_dict.get("bonus_points", {})
        breakdown: str = bp.get("breakdown", "")
        total: float = bp.get("total", 0)
        breakdown_lower = breakdown.lower()

        for resume_keywords, breakdown_fragments, max_deduction in GUARDED_BONUSES:
            # Check if any of these keywords actually appear in the resume
            present_in_resume = any(kw in resume_lower for kw in resume_keywords)
            if present_in_resume:
                continue  # legitimately awarded – skip

            # Check if the model mentioned this bonus in its breakdown
            mentioned_in_breakdown = any(
                frag in breakdown_lower for frag in breakdown_fragments
            )
            if not mentioned_in_breakdown:
                continue  # model didn't claim it – nothing to strip

            # Strip the hallucinated bonus: subtract up to max_deduction from total
            deducted = min(max_deduction, total)
            total = max(0, total - deducted)

            # Remove the offending clause from the breakdown string
            for frag in breakdown_fragments:
                # Remove "... + X points for GSoC ..." style clauses
                breakdown = re.sub(
                    rf"[+,]?\s*\d*\s*points?\s+for\s+[^,+\n]*{re.escape(frag)}[^,+\n]*",
                    "",
                    breakdown,
                    flags=re.IGNORECASE,
                )
                # Remove "GSoC ... (None explicitly listed)" style clauses
                breakdown = re.sub(
                    rf"[,+]?\s*{re.escape(frag)}[^,+\n]*",
                    "",
                    breakdown,
                    flags=re.IGNORECASE,
                )

            logger.info(
                f"🔍 Bonus sanitizer: removed hallucinated bonus for "
                f"{resume_keywords[0]!r} (not found in resume). "
                f"Deducted {deducted} points."
            )

        # Clean up stray punctuation left by regex removals
        breakdown = re.sub(r"^\s*[+,;]\s*", "", breakdown).strip(" ,+;")

        evaluation_dict["bonus_points"]["total"] = total
        evaluation_dict["bonus_points"]["breakdown"] = breakdown
        return evaluation_dict

    def _repair_evaluation_json(self, raw_text):
        """Extract evaluation data from malformed JSON using regex fallback."""
        score_categories = {}
        for cat in ['open_source', 'self_projects', 'production', 'technical_skills']:
            pattern = (
                rf'"{cat}"\s*:\s*\{{\s*"score"\s*:\s*([\d.]+)\s*,\s*'
                rf'"max"\s*:\s*(\d+)\s*,\s*'
                rf'"evidence"\s*:\s*"((?:[^"\\]|\\.)*)"\s*\}}'
            )
            m = re.search(pattern, raw_text, re.DOTALL)
            if m:
                score_categories[cat] = {
                    "score": float(m.group(1)),
                    "max": int(m.group(2)),
                    "evidence": m.group(3).replace('\\"', '"'),
                }
        if not score_categories:
            return None

        defaults = {'open_source': 35, 'self_projects': 30, 'production': 25, 'technical_skills': 10}
        for cat, mx in defaults.items():
            if cat not in score_categories:
                score_categories[cat] = {"score": 0, "max": mx, "evidence": "No data available."}

        # Bonus
        bm = re.search(r'"bonus_points"\s*:\s*\{\s*"total"\s*:\s*([\d.]+)\s*,\s*"breakdown"\s*:\s*"((?:[^"\\]|\\.)*)"\s*\}', raw_text, re.DOTALL)
        bonus = {"total": float(bm.group(1)), "breakdown": bm.group(2).replace('\\"', '"')} if bm else {"total": 0, "breakdown": "N/A"}

        # Deductions
        dm = re.search(r'"deductions"\s*:\s*\{\s*"total"\s*:\s*([\d.]+)\s*,\s*"reasons"\s*:\s*"((?:[^"\\]|\\.)*)"\s*\}', raw_text, re.DOTALL)
        deductions = {"total": float(dm.group(1)), "reasons": dm.group(2).replace('\\"', '"')} if dm else {"total": 0, "reasons": "N/A"}

        # Strengths
        sm = re.search(r'"key_strengths"\s*:\s*\[(.*?)\]', raw_text, re.DOTALL)
        strengths = re.findall(r'"((?:[^"\\]|\\.)*)"', sm.group(1)) if sm else ["Unable to parse strengths"]

        # Improvements
        im = re.search(r'"areas_for_improvement"\s*:\s*\[(.*?)\]', raw_text, re.DOTALL)
        improvements = re.findall(r'"((?:[^"\\]|\\.)*)"', im.group(1)) if im else ["Unable to parse improvements"]

        logger.info("[SCORE] Successfully repaired malformed JSON response")
        return {
            "scores": score_categories,
            "bonus_points": bonus,
            "deductions": deductions,
            "key_strengths": strengths or ["N/A"],
            "areas_for_improvement": improvements or ["N/A"],
        }

    def evaluate_resume(self, resume_text: str) -> EvaluationData:
        self._last_resume_text = resume_text
        full_prompt = self._load_evaluation_prompt(resume_text)

        MAX_ATTEMPTS = 2
        last_error = None

        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                system_message = self.template_manager.render_template(
                    "resume_evaluation_system_message"
                )
                if system_message is None:
                    raise ValueError(
                        "Failed to load resume evaluation system message template"
                    )

                chat_params = {
                    "model": self.model_name,
                    "messages": [
                        {"role": "system", "content": system_message},
                        {"role": "user", "content": full_prompt},
                    ],
                    "options": {
                        "stream": False,
                        "temperature": self.model_params.get("temperature", 0.5),
                        "top_p": self.model_params.get("top_p", 0.9),
                    },
                }

                # Add format parameter for structured output (use 'json' to avoid backend timeout/520 errors with large schemas)
                kwargs = {"format": "json"}
                # Use the appropriate provider to make the API call
                response = self.provider.chat(**chat_params, **kwargs)

                response_text = response["message"]["content"]
                response_text = extract_json_from_response(response_text)
                logger.error(f"🔤 Prompt response: {response_text}")

                # --- Parse JSON with repair fallback ---
                evaluation_dict = None
                try:
                    evaluation_dict = json.loads(response_text)
                except json.JSONDecodeError as json_err:
                    logger.warning(f"[SCORE] JSON parse failed (attempt {attempt}): {json_err} — attempting repair")
                    evaluation_dict = self._repair_evaluation_json(response_text)

                if not evaluation_dict or "scores" not in evaluation_dict:
                    logger.warning(f"[SCORE] Empty/incomplete response (attempt {attempt}), retrying…")
                    last_error = ValueError("Empty or incomplete evaluation response")
                    continue

                # Ensure all required top-level keys exist (LLM might return partial JSON)
                if "bonus_points" not in evaluation_dict:
                    evaluation_dict["bonus_points"] = {"total": 0, "breakdown": "No bonus points provided."}
                if "deductions" not in evaluation_dict:
                    evaluation_dict["deductions"] = {"total": 0, "reasons": "No deductions provided."}
                if "key_strengths" not in evaluation_dict:
                    evaluation_dict["key_strengths"] = ["N/A"]
                if "areas_for_improvement" not in evaluation_dict:
                    evaluation_dict["areas_for_improvement"] = ["N/A"]
                
                # Also ensure scores category is complete
                defaults = {'open_source': 35, 'self_projects': 30, 'production': 25, 'technical_skills': 10}
                for cat, mx in defaults.items():
                    if cat not in evaluation_dict["scores"]:
                        evaluation_dict["scores"][cat] = {"score": 0, "max": mx, "evidence": "No data available."}

                # ── Post-processing: strip hallucinated bonus points ──
                evaluation_dict = self._sanitize_bonus_points(evaluation_dict, resume_text)

                evaluation_data = EvaluationData(**evaluation_dict)
                return evaluation_data

            except Exception as e:
                logger.error(f"Error evaluating resume (attempt {attempt}/{MAX_ATTEMPTS}): {str(e)}")
                last_error = e
                if attempt < MAX_ATTEMPTS:
                    logger.info("[SCORE] Retrying evaluation…")
                    continue

        raise last_error
