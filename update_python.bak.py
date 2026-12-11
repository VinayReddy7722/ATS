import os
import sys
import json
import hashlib
import mimetypes
import datetime
import logging
import shutil
import traceback
import mysql.connector
from mysql.connector import pooling
from conn_ats import *
from textextractor import TextExtractor
import re
import logging
import traceback
import glob
import PyPDF2
import docx  # Add python-docx import
from doc_parser import extract_text_from_word  # Import doc parser
import subprocess
import requests
import time
import uuid

# Import DuplicateResumeTracker for email notifications
try:
    from duplicate_resume_tracker import DuplicateResumeTracker
except ImportError:
    DuplicateResumeTracker = None
    logging.warning("DuplicateResumeTracker not available - duplicate notifications will be disabled")

# ---------------------------------------------------------------------------
# Resume Scoring Integration (score.py from hiring-agent-main)
# ---------------------------------------------------------------------------
_SCORE_MODULE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'hiring-agent-main')

def _import_score_module():
    """Lazy-import score.py from hiring-agent-main, injecting its directory into sys.path."""
    if _SCORE_MODULE_DIR not in sys.path:
        sys.path.insert(0, _SCORE_MODULE_DIR)
    try:
        import score as _score_mod
        return _score_mod
    except Exception as _e:
        logging.warning(f"[SCORE] Could not import score module: {_e}")
        return None


def score_candidate_from_data(data: dict) -> str:
    """
    Build a JSONResume object from the parsed candidate data dict,
    run the AI evaluator, and return a formatted plain-text report
    suitable for storing in the candidate's Misc. Notes field.

    Returns an empty string if scoring is unavailable or fails.
    """
    _original_cwd = os.getcwd()
    try:
        # Temporarily change CWD to the hiring-agent-main directory so that
        # __file__-relative paths in template_manager.py resolve correctly.
        os.chdir(_SCORE_MODULE_DIR)

        # Explicitly load .env with override=True every time this function is
        # called. load_dotenv() in prompt.py only runs once (at module import
        # time), so if the module was already imported before CWD was correct,
        # OLLAMA_URL / DEFAULT_MODEL would be wrong.
        try:
            from dotenv import load_dotenv as _load_dotenv
            _env_file = os.path.join(_SCORE_MODULE_DIR, '.env')
            _load_dotenv(_env_file, override=True)
            # Score module endpoint failover:
            #   Primary : https://llm-backup.mlopssol.ca/ → gemma4:e2b
            #   Fallback: https://llm.mlopssol.ca/        → gemma3:4b
            import requests as _requests
            _score_endpoints = [
                ('https://llm-backup.mlopssol.ca/', 'gemma4:e2b'),
                ('https://llm.mlopssol.ca/',        'gemma3:4b'),
            ]
            _ollama_url = _score_endpoints[0][0]   # default
            _correct_model = _score_endpoints[0][1]
            for _ep_url, _ep_model in _score_endpoints:
                try:
                    _hc = _requests.get(f"{_ep_url}api/tags", timeout=5)
                    if _hc.status_code == 200:
                        _ollama_url = _ep_url
                        _correct_model = _ep_model
                        logging.info(f"[SCORE] ✓ Ollama endpoint responding: {_ep_url}")
                        break
                    else:
                        logging.warning(f"[SCORE] ✗ Ollama endpoint returned status {_hc.status_code}: {_ep_url}")
                except Exception as _ep_err:
                    logging.warning(f"[SCORE] ✗ Ollama endpoint unreachable: {_ep_url} - {_ep_err}")
            else:
                # None responded; use primary as a last-ditch attempt
                logging.warning("[SCORE] All endpoints unreachable — defaulting to primary")
                _ollama_url = _score_endpoints[0][0]
                _correct_model = _score_endpoints[0][1]

            os.environ['OLLAMA_URL'] = _ollama_url
            os.environ['OLLAMA_HOST'] = _ollama_url
            logging.info(f"[SCORE] OLLAMA_HOST set to: {_ollama_url}")
        except Exception as _dotenv_err:
            logging.warning(f"[SCORE] Could not load .env: {_dotenv_err}")

        # Set the selected model
        os.environ['DEFAULT_MODEL'] = _correct_model

        # Import the score module (may already be cached in sys.modules)
        _score_mod = _import_score_module()
        if _score_mod is None:
            return ""

        # Patch DEFAULT_MODEL in every already-imported hiring-agent module.
        # Must run AFTER _import_score_module() so the modules exist in sys.modules.
        # Using 'from prompt import DEFAULT_MODEL' in those modules creates a
        # local copy, so we must patch each module's own namespace directly.
        import sys as _sys
        for _mod_name in ('prompt', 'pdf', 'evaluator', 'score'):
            if _mod_name in _sys.modules:
                _mod = _sys.modules[_mod_name]
                if hasattr(_mod, 'DEFAULT_MODEL'):
                    _mod.DEFAULT_MODEL = _correct_model
        logging.info(f"[SCORE] DEFAULT_MODEL forced to: {_correct_model}")

        # Import Pydantic models from hiring-agent-main
        from models import (
            JSONResume, Basics, Location, Profile,
            Work, Education, Skill, Project, Certificate, Award,
        )
        from score import _evaluate_resume, format_evaluation_report, find_profile
        from github import fetch_and_display_github_info

        pd = data.get('personal_details', {}) or {}

        # --- Basics ---
        name = f"{pd.get('first_name', '')} {pd.get('last_name', '')}".strip() or "Candidate"
        profiles = []
        linkedin = pd.get('linkedin_url') or pd.get('linkedin') or ''
        github_url = pd.get('github_url') or pd.get('github') or ''
        if linkedin:
            profiles.append(Profile(network="LinkedIn", url=linkedin))
        if github_url:
            profiles.append(Profile(network="Github", url=github_url))
        loc = Location(
            address=pd.get('address') or None,
            city=pd.get('city') or None,
            region=pd.get('state') or None,
            postalCode=pd.get('zip') or None,
        )
        basics = Basics(
            name=name,
            email=pd.get('email') or None,
            phone=pd.get('phone') or None,
            location=loc,
            profiles=profiles or None,
        )

        # --- Work ---
        work_list = []
        for w in (data.get('work_experience') or data.get('relevant_experience') or []):
            if not isinstance(w, dict):
                continue
            work_list.append(Work(
                name=w.get('company') or w.get('organization') or None,
                position=w.get('title') or w.get('position') or w.get('role') or None,
                startDate=w.get('startDate') or w.get('start_date') or None,
                endDate=w.get('endDate') or w.get('end_date') or None,
                summary=w.get('description') or w.get('summary') or None,
                highlights=w.get('highlights') or None,
            ))

        # --- Education ---
        edu_list = []
        for e in (data.get('education_details') or []):
            if not isinstance(e, dict):
                continue
            edu_list.append(Education(
                institution=e.get('institution') or e.get('college') or e.get('school') or None,
                area=e.get('field') or e.get('degree') or None,
                studyType=e.get('degree') or e.get('study_type') or None,
                endDate=str(e.get('graduationYear') or e.get('year') or '') or None,
                score=str(e.get('gpa') or e.get('percentage') or '') or None,
            ))

        # --- Skills ---
        skills_list = []
        raw_skills = data.get('key_skills') or data.get('skills') or []
        if isinstance(raw_skills, str):
            raw_skills = [s.strip() for s in raw_skills.split(',') if s.strip()]
        for s in raw_skills:
            if s:
                skills_list.append(Skill(name=str(s)))

        # --- Projects ---
        proj_list = []
        for p in (data.get('projects') or []):
            if not isinstance(p, dict):
                continue
            proj_list.append(Project(
                name=p.get('title') or p.get('project_name') or p.get('name') or None,
                description=p.get('description') or p.get('summary') or None,
                startDate=p.get('startDate') or p.get('start_date') or None,
                endDate=p.get('endDate') or p.get('end_date') or None,
                technologies=p.get('technologies') or p.get('tech_stack') or None,
            ))

        # --- Certificates ---
        certs_list = []
        for c in (data.get('certifications') or []):
            if isinstance(c, dict):
                certs_list.append(Certificate(
                    name=c.get('name') or c.get('title') or None,
                    date=str(c.get('date') or '') or None,
                    issuer=c.get('issuer') or None,
                ))
            elif c:
                certs_list.append(Certificate(name=str(c)))

        # --- Awards ---
        awards_list = []
        for a in (data.get('awards') or []):
            if isinstance(a, dict):
                awards_list.append(Award(
                    title=a.get('title') or a.get('name') or None,
                    date=str(a.get('date') or '') or None,
                    summary=a.get('description') or None,
                ))
            elif a:
                awards_list.append(Award(title=str(a)))

        resume_data = JSONResume(
            basics=basics,
            work=work_list or None,
            education=edu_list or None,
            skills=skills_list or None,
            projects=proj_list or None,
            certificates=certs_list or None,
            awards=awards_list or None,
        )

        # --- Fetch GitHub data if profile link present ---
        github_data = {}
        github_profile = find_profile(basics.profiles or [], "Github")
        if github_profile:
            try:
                logging.info(f"[SCORE] Fetching GitHub data for {github_profile.url}")
                github_data = fetch_and_display_github_info(github_profile.url) or {}
            except Exception as _gh_err:
                logging.warning(f"[SCORE] GitHub fetch failed: {_gh_err}")

        # --- Run evaluation ---
        logging.info(f"[SCORE] Running AI evaluation for: {name}")
        evaluation = _evaluate_resume(resume_data, github_data or None)
        if evaluation is None:
            logging.warning("[SCORE] Evaluation returned None")
            return ""

        report = format_evaluation_report(evaluation, name)
        logging.info(f"[SCORE] Evaluation complete. Score report length: {len(report)} chars")
        return report

    except Exception as _score_err:
        logging.warning(f"[SCORE] score_candidate_from_data failed: {_score_err}")
        logging.debug(traceback.format_exc())
        return ""
    finally:
        # Restore original working directory regardless of success/failure.
        os.chdir(_original_cwd)
# ---------------------------------------------------------------------------

# Constants
DOWNLOAD_DIR = '/home/ajay/cronjob/resumes_screativesoft/downloaded'

# Database configuration
DB_CONFIG = {
    'host': 'localhost',
    'database': 'ats',
    'user': 'atsadmin',
    'password': 'admin123'
}



# Use LLM Config Manager to get configured LLM (Ollama Local or Hugging Face)
from llm_config_manager import get_llm, get_llm_config

# Lazy initialization - will be set when first used
ollama_llm = None
llm_config = None

def normalize_personal_name(candidate_json, logger=None):
    """Normalize/split personal_details first_name/last_name fields.

    Rules:
    - If `first_name` contains multiple words:
      - Split into first word (first_name) and remaining words (last_name)
      - Ignore existing `last_name` if it appears to be incorrect (all caps, single word that might be a skill/cert)
    - If `first_name` has 1 word and `last_name` has multiple words:
      - Keep as-is
    - If only one field is present, attempt to split it
    """
    try:
        if not isinstance(candidate_json, dict):
            return candidate_json
        pd = candidate_json.get('personal_details') or {}
        if not isinstance(pd, dict):
            return candidate_json

        fname = (pd.get('first_name') or '').strip()
        lname = (pd.get('last_name') or '').strip()

        def assign(f, l):
            pd['first_name'] = f or ''
            pd['last_name'] = l or ''
            candidate_json['personal_details'] = pd

        def is_likely_invalid_lastname(s):
            """Check if last_name looks like a skill/cert/section header rather than a name."""
            if not s:
                return False
            # Single letters (like "J", "K") are valid last name initials - KEEP THEM
            if len(s) == 1:
                return False
            # Multi-character all-caps words (2-6 chars) are likely certs/skills (e.g., "FICO", "AWS", "PMP")
            if s.isupper() and len(s.split()) == 1 and 2 <= len(s) <= 6:
                return True
            # Check for common section headers (case-insensitive)
            invalid_keywords = ['summary', 'profile', 'objective', 'resume', 'cv', 'experience', 'education', 'skills', 'professional']
            if s.lower() in invalid_keywords:
                return True
            return False

        # If no first and last, nothing to do
        if not fname and not lname:
            return candidate_json

        # If first only
        if fname and not lname:
            parts = [p for p in fname.split() if p]
            if len(parts) == 1:
                assign(parts[0], '')
            elif len(parts) == 2:
                assign(parts[0], parts[1])
            else:
                assign(parts[0], ' '.join(parts[1:]))
            if logger:
                logger.debug(f"[NAME NORM] Normalized from first_only: '{fname}' -> first='{pd['first_name']}', last='{pd['last_name']}'")
            return candidate_json

        # If last only
        if lname and not fname:
            parts = [p for p in lname.split() if p]
            if len(parts) == 1:
                assign(parts[0], '')
            elif len(parts) == 2:
                assign(parts[0], parts[1])
            else:
                assign(parts[0], ' '.join(parts[1:]))
            if logger:
                logger.debug(f"[NAME NORM] Normalized from last_only: '{lname}' -> first='{pd['first_name']}', last='{pd['last_name']}'")
            return candidate_json

        # If both present:
        fparts = [p for p in fname.split() if p]
        
        # If first_name has multiple words, split it and ignore existing last_name if it looks invalid
        if len(fparts) >= 2:
            if is_likely_invalid_lastname(lname):
                # Last name looks like a skill/cert, ignore it and split first_name
                assign(fparts[0], ' '.join(fparts[1:]))
                if logger:
                    logger.debug(f"[NAME NORM] Normalized (ignored invalid last '{lname}'): '{fname}' -> first='{pd['first_name']}', last='{pd['last_name']}'")
            else:
                # Split first_name, replace last_name
                assign(fparts[0], ' '.join(fparts[1:]))
                if logger:
                    logger.debug(f"[NAME NORM] Normalized from both_present: '{fname}' + '{lname}' -> first='{pd['first_name']}', last='{pd['last_name']}'")
            return candidate_json

        # If first_name is single word and last_name exists, keep as-is
        if len(fparts) == 1 and lname:
            # Check if last_name is invalid even with single-word first_name
            if is_likely_invalid_lastname(lname):
                assign(fname, '')
                if logger:
                    logger.debug(f"[NAME NORM] Single-word first, removed invalid last: first='{fname}', last=''")
            else:
                if logger:
                    logger.debug(f"[NAME NORM] Kept as-is: first='{fname}', last='{lname}'")
            return candidate_json

        # Default: keep existing
        return candidate_json
    except Exception as e:
        if logger:
            logger.warning(f"normalize_personal_name failed: {e}")
        return candidate_json

def _ensure_llm_initialized():
    """Initialize LLM on first use with proper error handling"""
    global ollama_llm, llm_config
    if ollama_llm is None:
        try:
            ollama_llm = get_llm()
            llm_config = get_llm_config()
            logging.info(f"Using LLM Provider: {llm_config.get_provider()}")
            
            # Log Ollama URLs if using ollama_local provider
            if llm_config.get_provider() == 'ollama_local':
                primary_url = llm_config.config.get('ollama.local.base_url', 'Not configured')
                backup_url = llm_config.config.get('ollama.local.backup_url', 'Not configured')
                model = llm_config.config.get('ollama.local.model', 'Not configured')
                
                logging.info(f"Ollama Primary URL: {primary_url}")
                logging.info(f"Ollama Backup URL: {backup_url}")
                logging.info(f"Ollama Model: {model}")
            logging.info("✓ LLM initialized successfully for Q&A generation")
        except ValueError as e:
            # Configuration error - this is fatal
            print(f"\n{str(e)}")
            raise SystemExit(1)
        except Exception as e:
            # LLM connection failed - log warning and return None to trigger fallback
            logging.warning(f"⚠ LLM initialization failed: {str(e)}")
            logging.warning("⚠ Will use template-based Q&A generation instead of AI")
            ollama_llm = None  # Explicitly set to None
            return None
    return ollama_llm

# Configure logging with UTF-8 encoding
import sys

# NOTE: Logging is configured by the main script (get-mail.py).
# Imported modules should NOT call logging.basicConfig() to avoid duplicate handlers.

# Function to enclose a string with double quotes
def enclose_with_double_quotes(data):
    #return '"' + data + '"'
    return data

def log_trace(func):
    """Decorator for function tracing - currently disabled to reduce log noise"""
    def wrapper(*args, **kwargs):
        # Disabled: logging.debug(f"Entering {func.__name__}")
        result = func(*args, **kwargs)
        # Disabled: logging.debug(f"Exiting {func.__name__}")
        return result
    return wrapper

SITE_ID = 1
ENTERED_BY = 1
OPENCATS_PATH=""


# HUGGINGFACE_API_KEY removed for security. Use environment variable HF_API_KEY instead.
hf_api_key = os.environ.get("HF_API_KEY", "")

def extract_qa_pairs(response_text):
    lines = response_text.splitlines()
    qa_lines = []
    in_qa_section = False
    for line in lines:
        stripped = line.strip()
        # Start including lines at the first Q: or numbered question
        if not in_qa_section and (stripped.startswith("Q:") or (stripped and stripped[0].isdigit() and stripped[1:3] == '. ')):
            in_qa_section = True
        if in_qa_section:
            # Stop if we hit "Resume Data:" or a JSON block
            if stripped.startswith("Resume Data:") or stripped.startswith("{") or stripped.startswith("["):
                break
            # Convert numbered questions to Q: format
            if stripped and stripped[0].isdigit() and stripped[1:3] == '. ':
                question = stripped[3:].strip()
                qa_lines.append(f"Q: {question}")
            else:
                qa_lines.append(stripped)
    # Remove trailing empty lines
    while qa_lines and not qa_lines[-1]:
        qa_lines.pop()
    return "\n".join(qa_lines).strip()


# Use Ollama LLM to generate Q&A pairs
def generate_dynamic_qa_ollama(candidate_data):
    def chunk_text(text, max_length=1000):
        # Split text into chunks of max_length characters (smaller for faster LLM response)
        chunks = []
        current = []
        current_len = 0
        for line in text.splitlines():
            if current_len + len(line) > max_length:
                chunks.append('\n'.join(current))
                current = []
                current_len = 0
            current.append(line)
            current_len += len(line)
        if current:
            chunks.append('\n'.join(current))
        return chunks

    try:
        llm = _ensure_llm_initialized()
        if llm is None:
            logging.warning("LLM not available, using template Q&A")
            return generate_template_qa(candidate_data)
        logging.info("[LLM] Invoking LLM for chunked Q&A generation...")
        # Convert candidate_data to text for chunking
        candidate_text = json.dumps(candidate_data, ensure_ascii=False, indent=2)
        chunks = chunk_text(candidate_text, max_length=2500)
        all_qa = []
        for idx, chunk in enumerate(chunks):
            logging.info(f"[LLM] Sending chunk {idx+1}/{len(chunks)} to LLM (length: {len(chunk)})")
            prompt = f"""
You are an expert technical recruiter. Extract the following structured JSON from the candidate's resume chunk below:

{{
    "personal_details": {{
        "first_name": "",
        "last_name": "",
        "email": "",
        "phone": "",
        "address": "",
        "linkedin_url": ""
    }},
    "projects": [
        {{
            "title": "",
            "description": ""
        }}
    ],
    "education_details": [
        {{
            "degree": "",
            "institution": "",
            "graduationYear": ""
        }}
    ]
    // ...other fields as needed
}}

Resume Data (chunk {idx+1}/{len(chunks)}):
{chunk}

Return ONLY the JSON above, filled with all available details from the resume chunk. If a field is missing, leave it as an empty string.
"""
            import threading
            merged = {
                'education_details': [],
                'projects': [],
                'work_experience': [],
                'certifications': [],
                'awards': [],
                'volunteer_work': [],
                'skills': [],
                'personal_details': {},
            }
            # For each list field, collect all non-empty items from all chunks
            for chunk in chunked_jsons:
                if not isinstance(chunk, dict):
                    continue
                for field in ['education_details', 'projects', 'work_experience', 'certifications', 'awards', 'volunteer_work', 'skills']:
                    items = chunk.get(field)
                    if items:
                        # Always add all items from every chunk, even if duplicates or partial
                        if isinstance(items, list):
                            merged[field].extend(items)
                        elif isinstance(items, str) and items.strip():
                            merged[field].append(items.strip())
                # For personal_details, merge all keys from all chunks
                pd = chunk.get('personal_details')
                if pd and isinstance(pd, dict):
                    for k, v in pd.items():
                        if v:
                            merged['personal_details'][k] = v
            # Optionally deduplicate lists (preserve order)
            for field in ['education_details', 'projects', 'work_experience', 'certifications', 'awards', 'volunteer_work', 'skills']:
                seen = set()
                deduped = []
                for item in merged[field]:
                    # Use str(item) for deduplication
                    key = str(item)
                    if key not in seen:
                        seen.add(key)
                        deduped.append(item)
                merged[field] = deduped
            return merged
        all_qa.extend([q for q in qa_only.split('\n\n') if q.strip()])
        # Deduplicate Q&A pairs
        seen = set()
        deduped_qa = []
        for qa in all_qa:
            if qa not in seen:
                deduped_qa.append(qa)
                seen.add(qa)
        # Return up to 7 Q&A pairs
        if not deduped_qa:
            logging.warning("Ollama LLM returned empty Q&A, using template.")
            return generate_template_qa(candidate_data)
        return '\n\n'.join(deduped_qa[:7])
    except Exception as e:
        logging.error(f"Ollama LLM error: {e}")
        return generate_template_qa(candidate_data)

def generate_template_qa(candidate_data):
    """Generate comprehensive template Q&A based on candidate's actual resume data"""
    personal = candidate_data.get('personal_details', {})
    work = candidate_data.get('work_experience', [])
    projects = candidate_data.get('projects', [])
    certifications = candidate_data.get('certifications', [])
    skills = candidate_data.get('key_skills', []) or candidate_data.get('skills', [])
    education = candidate_data.get('education_details', [])
    
    # Extract candidate information
    name = personal.get('first_name', '') + ' ' + personal.get('last_name', '')
    name = name.strip()
    
    # Get work experience details
    company1 = work[0]['company'] if work else 'their previous company'
    role1 = work[0]['title'] if work else 'their role'
    desc1 = work[0]['description'] if work and work[0].get('description') else 'various responsibilities'
    duration1 = work[0].get('duration', '') if work else ''
    
    # Get project details
    project1 = projects[0]['title'] if projects and projects[0].get('title') else 'various projects'
    project_desc = projects[0]['description'] if projects and projects[0].get('description') else 'technical implementations'
    
    # Get skills
    skills_text = ', '.join(skills[:5]) if isinstance(skills, list) and skills else str(skills) if skills else 'various technologies'
    
    # Get education
    education_text = ''
    if education:
        latest_edu = education[0]
        degree = latest_edu.get('degree', '')
        institution = latest_edu.get('institution', '')
        if degree and institution:
            education_text = f"{degree} from {institution}"
    
    # Technical/Project Q&A only
    technical_qa = []
    technical_qa.append(f"Q: Can you describe your role and responsibilities at {company1}?\nA: At {company1}, I worked as a {role1} where I {desc1}. This role involved {duration1 if duration1 else 'various technical and operational responsibilities' }.")
    if project1 != 'various projects':
        technical_qa.append(f"Q: What was the most challenging project you worked on?\nA: One of the most challenging projects was {project1}, where I {project_desc}. This project required deep technical knowledge and problem-solving skills.")
    else:
        technical_qa.append(f"Q: What types of projects did you work on in your most recent role?\nA: In my role at {company1}, I worked on {project_desc}, which involved {skills_text}. These projects required both technical expertise and collaboration with cross-functional teams.")
    technical_qa.append(f"Q: Which technologies and tools are you most proficient with?\nA: I have extensive experience with {skills_text}. I've used these technologies in various projects and continue to stay updated with the latest developments in these areas.")
    technical_qa.append(f"Q: How do you approach problem-solving in technical projects?\nA: I approach problem-solving by first understanding the requirements, breaking down complex issues into manageable parts, researching solutions, and implementing the most effective approach while considering scalability and maintainability.")
    technical_qa.append(f"Q: Can you describe a time when you had to learn a new technology quickly?\nA: I frequently need to learn new technologies for projects. I approach this by studying documentation, practicing with sample projects, and applying the knowledge to real-world scenarios. This adaptability has been crucial in my career growth.")
    # Only return technical/project Q&A
    return '\n\n'.join(technical_qa)

# --- LLM JSON schema correction and phone fix helpers ---
def correct_llm_json_schema(llm_json):
    # Map 'personalData' to 'personal_details' if present
    if 'personal_details' not in llm_json:
        # Try to use 'personalData' if available
        personal_data = llm_json.get('personalData', {})
        # Try to split 'name' into first/last
        name = llm_json.get('name', '')
        first_name = ''
        last_name = ''
        if name:
            name_parts = name.strip().split()
            if len(name_parts) > 1:
                first_name = name_parts[0]
                last_name = ' '.join(name_parts[1:])
            else:
                first_name = name_parts[0]
                last_name = ''
        # Prefer email/phone/address from top-level, fallback to personalData
        last_name_final = last_name or personal_data.get('last_name', '')
        # If last_name is still empty, set to '.' as placeholder
        if not last_name_final:
            last_name_final = '.'
        llm_json['personal_details'] = {
            'first_name': first_name or personal_data.get('first_name', ''),
            'last_name': last_name_final,
            'email': llm_json.get('email', personal_data.get('email', '')),
            'phone': llm_json.get('phone', personal_data.get('phone', '')),
            'address': llm_json.get('contactAddress', personal_data.get('address', '')),
            'linkedin_url': llm_json.get('linkedin_url', personal_data.get('linkedin_url', ''))
        }
    # Map 'education' to 'education_details'
    if 'education_details' not in llm_json and 'education' in llm_json:
        llm_json['education_details'] = llm_json['education']
    # Map 'work' or 'experience' to 'work_experience'
    if 'work_experience' not in llm_json:
        if 'work' in llm_json:
            llm_json['work_experience'] = llm_json['work']
        elif 'experience' in llm_json:
            llm_json['work_experience'] = llm_json['experience']
    # Map 'project' to 'projects'
    if 'projects' not in llm_json and 'project' in llm_json:
        llm_json['projects'] = llm_json['project']
    # Map 'certification' to 'certifications'
    if 'certifications' not in llm_json and 'certification' in llm_json:
        llm_json['certifications'] = llm_json['certification']
    # Map 'award' to 'awards'
    if 'awards' not in llm_json and 'award' in llm_json:
        llm_json['awards'] = llm_json['award']
    return llm_json

def fix_phone_format(phone):
    import re
    if not phone:
        return ''
    digits = re.sub(r'\D', '', phone)
    if 9 <= len(digits) <= 13:
        return digits
    return ''

def classify_projects_strictly(projects, logger=None):
    """
    Strictly classify projects into current and previous with NO description leakage.
    
    CURRENT PROJECT:
    - Returns the FULL project object (title, description, company, dates)
    - Selected by: no endDate OR latest endDate
    
    PREVIOUS PROJECTS:
    - Returns a list of TITLES ONLY (strings, not objects)
    - Formatted as numbered list: "1. Title1\n2. Title2\n3. Title3"
    - NO descriptions included
    
    Args:
        projects: List of project dictionaries with title, description, startDate, endDate
        logger: Optional logging object for debugging
        
    Returns:
        tuple: (current_project_object, previous_projects_titles_string)
    """
    from dateutil import parser as date_parser
    import re
    
    if not projects:
        return None, ""
    
    def parse_date_safe(date_str):
        if not date_str or not str(date_str).strip():
            return None
        try:
            date_str = re.sub(r'([A-Za-z]{3,9})-(\d{4})', r'\1 \2', str(date_str))
            return date_parser.parse(date_str, fuzzy=True, default=None)
        except Exception:
            return None
    
    # Filter projects to only include dictionaries
    projects = [p for p in projects if isinstance(p, dict)]

    # First, look for any project with no endDate or empty endDate
    current_project = None
    for proj in projects:
        if not proj.get('endDate') or str(proj.get('endDate')).strip() == '':
            current_project = proj
            break
    
    # If all projects have endDate, pick the one with the latest endDate
    if not current_project and projects:
        projects_with_end = [(proj, parse_date_safe(proj.get('endDate'))) for proj in projects]
        projects_with_end = [p for p in projects_with_end if p[1] is not None]
        if projects_with_end:
            projects_with_end.sort(key=lambda x: x[1], reverse=True)
            current_project = projects_with_end[0][0]
        else:
            # If all endDates are missing, pick the first project as current
            current_project = projects[0]
    
    # Format previous projects as titles-only numbered list
    previous_projects_list = [p for p in projects if p is not current_project]
    
    if previous_projects_list:
        # Extract ONLY titles, format as numbered list
        previous_titles = []
        for i, proj in enumerate(previous_projects_list, 1):
            title = proj.get('title', proj.get('project_name', 'Untitled Project'))
            previous_titles.append(f"{i}. {title}")
        previous_projects_str = "\n".join(previous_titles)
    else:
        previous_projects_str = ""
    
    # Log the classification for debugging
    if logger:
        logger.info(f"[PROJECT CLASSIFICATION] Total projects: {len(projects)}")
        if current_project:
            logger.info(f"[PROJECT CLASSIFICATION] Current project: {current_project.get('title', 'N/A')}")
        logger.info(f"[PROJECT CLASSIFICATION] Previous projects count: {len(previous_projects_list)}")
        if previous_projects_str:
            logger.info(f"[PROJECT CLASSIFICATION] Previous projects formatted:\n{previous_projects_str}")
    
    return current_project, previous_projects_str

# Define a function to add a candidate to the database
@log_trace
def add_candidate(data, source, user_id, conn, sender_email=None, sender_name=None):
    """
    Add a candidate to the database in 3 steps:
    1. Insert into candidate table
    2. Fetch candidate_id
    3. Insert extra fields into extra_field using candidate_id and data_item_type=100

    Args:
        data: Candidate data dictionary
        source: Source of the candidate
        user_id: User ID who added the candidate
        conn: Database connection
        sender_email: Email of the person who sent the resume (for duplicate notifications)
        sender_name: Name of the person who sent the resume (for duplicate notifications)
    
    Returns:
        tuple: (success: bool, result: int or str)
            - If success=True: result is candidate_id
            - If success=False: result is error message string
    """
    # Helper to clean project title prefix
    def clean_project_title(title):
        import re
        if not title:
            return title
        return re.sub(r'^Project:\s*\d+\s*-\s*', '', title).strip()

    # Clean project titles in all project lists
    for proj in data.get('projects', []):
        if isinstance(proj, dict) and 'title' in proj:
            proj['title'] = clean_project_title(proj['title'])
    # Clean in projects_worked if present
    for proj in data.get('projects_worked', []):
        if isinstance(proj, dict) and 'title' in proj:
            proj['title'] = clean_project_title(proj['title'])

    # After current/previous project logic:
    # Rename 'projects_worked' to 'projects' if present
    if 'projects_worked' in data:
        if not data.get('projects'):
            data['projects'] = data['projects_worked']
        del data['projects_worked']

    # Classify projects with STRICT separation (no description leakage)
    projects = data.get('projects', [])
    current_project, previous_projects_str = classify_projects_strictly(projects, logger=logging)
    
    # Store formatted results
    previous_projects = []  # Empty list to maintain compatibility with old code

    # Add to data for downstream use
    if current_project:
        data['current_project'] = current_project
        # Set company name and start date if available
        if 'company' in current_project:
            data['current_project_company_name'] = current_project['company']
        else:
            # Try to extract company from title if not present
            title = current_project.get('title', '')
            # Heuristic: company is after last '-' if present
            if '-' in title:
                data['current_project_company_name'] = title.split('-')[-1].strip()
        if 'startDate' in current_project:
            data['current_project_start_date'] = current_project['startDate']
        elif 'start_date' in current_project:
            data['current_project_start_date'] = current_project['start_date']
        else:
            data['current_project_start_date'] = ''
    # Store previous projects as titles-only string (NO descriptions)
    if previous_projects_str:
        data['previous_projects_titles'] = previous_projects_str
    else:
        data['previous_projects_titles'] = ''
    import re  # Import re at function level to avoid "referenced before assignment" errors
    cursor = None
    try:
        logging.debug("Starting add_candidate function")
        logging.debug(f"Data received: {data}")
        
        # Start transaction
        conn.start_transaction()
        cursor = conn.cursor(buffered=True)
        
        # Set timeout for this session
        cursor.execute("SET SESSION wait_timeout = 300")  # 5 minutes
        cursor.execute("SET SESSION interactive_timeout = 300")  # 5 minutes
        
        # Extract data with validation
        personal_details = data.get('personal_details', {})
        education_details = data.get('education_details', [])
        work_experience = data.get('work_experience', [])
        key_skills = data.get('key_skills', []) or data.get('skills', [])
        misc_notes = data.get('misc_notes', [])
        total_experience = data.get('total_experience', '')
        career_objective = data.get('career_objective', '')
        workshops = data.get('workshops', [])
        other_activities = data.get('other_activities', [])
        declaration = data.get('declaration', '')
        awards = data.get('awards', [])
        certifications = data.get('certifications', [])
        volunteer_work = data.get('volunteer_work', [])
        projects = data.get('projects', [])

        # Map 'achievements' to 'awards' if present
        achievements = data.get('achievements', [])
        if achievements:
            # If awards is empty, set it to achievements
            if not awards:
                awards = achievements
            else:
                # Merge achievements into awards if both present
                if isinstance(awards, list):
                    awards.extend([a for a in achievements if a not in awards])
                elif isinstance(awards, str):
                    # Convert to list and merge
                    awards = [awards] + [a for a in achievements if a not in [awards]]
            # Also, if certifications is empty, optionally add achievements to certifications
            if not certifications:
                certifications = achievements

        # --- Auto-populate city/state from address if missing - ENHANCED to infer state from city ---
        address_val = personal_details.get('address', '').strip()
        city_val = personal_details.get('city', '').strip()
        state_val = personal_details.get('state', '').strip()
        zip_val = personal_details.get('zip', '').strip()
        
        logging.debug(f"[ADDRESS DEBUG] Before processing - city='{city_val}', state='{state_val}', zip='{zip_val}'")
        
        # Remove country field if present (we ignore country)
        if 'country' in personal_details:
            del personal_details['country']
        
        # List of country names to filter out from address (defined at top level for all blocks)
        COUNTRIES_TO_IGNORE = ['india', 'usa', 'united states', 'uk', 'united kingdom', 'canada', 'australia', 'germany', 'france', 'singapore', 'dubai', 'uae', 'pincode', 'pin code', 'zip code', 'postal code', 'pin', 'zip']
        
        # Load city_state_map for inferring state from city
        city_state_map_local = {}
        try:
            import csv
            from pathlib import Path
            csvp = Path('config') / 'city_state_map.csv'
            if csvp.exists():
                with csvp.open(encoding="utf-8") as fh:
                    for r in csv.DictReader(fh):
                        c = (r.get("city") or "").strip().lower()
                        s = (r.get("state") or "").strip()
                        z = (r.get("zip") or "").strip()
                        if c and s:
                            city_state_map_local[c] = (s, z)
                logging.debug(f"[ADDRESS DEBUG] Loaded {len(city_state_map_local)} cities from city_state_map.csv")
            else:
                logging.warning(f"[ADDRESS DEBUG] city_state_map.csv not found at {csvp}")
        except Exception as e:
            logging.warning(f"Could not load city_state_map.csv: {e}")
        
        # Only update if city/state are missing or 'Not specified', and address looks like 'City, State' or 'City, State, ...'
        if (not city_val or city_val.lower() == 'not specified' or city_val == '') and address_val:
            import re
            # Match patterns like 'Bangalore, Karnataka' or 'Bangalore, Karnataka, India' or 'Chennai, India'
            m = re.match(r'^([A-Za-z .\-]+),\s*([A-Za-z .\-]+)(?:,|$)(.*)$', address_val)
            if m:
                extracted_city = m.group(1).strip()
                extracted_second = m.group(2).strip()  # Could be state or country
                rest = m.group(3).strip(', ').strip()
                
                # Check if extracted_second is actually a country (if so, ignore it and use city_state_map)
                is_country = extracted_second.lower() in COUNTRIES_TO_IGNORE
                
                # Set city
                if not city_val or city_val.lower() == 'not specified':
                    personal_details['city'] = extracted_city
                    city_val = extracted_city  # Update for state inference below
                
                # Determine state: use city_state_map if extracted_second is a country, otherwise use extracted_second
                if not state_val or state_val.lower() == 'not specified':
                    if is_country:
                        # extracted_second is a country, infer state from city using map
                        city_lc = extracted_city.lower()
                        if city_lc in city_state_map_local:
                            inferred_state, inferred_zip = city_state_map_local[city_lc]
                            personal_details['state'] = inferred_state
                            logging.info(f"Inferred state for city '{extracted_city}': {inferred_state} (ignored country: {extracted_second})")
                            # Also set zip if missing
                            if (not zip_val or zip_val.lower() == 'not specified') and inferred_zip:
                                personal_details['zip'] = inferred_zip
                                logging.info(f"Inferred zip for city '{extracted_city}': {inferred_zip}")
                    else:
                        # extracted_second is a valid state
                        personal_details['state'] = extracted_second
                
                # Clean address: remove country from rest if present
                if rest:
                    rest_lower = rest.lower()
                    for country in COUNTRIES_TO_IGNORE:
                        if country in rest_lower:
                            rest = re.sub(r'\b' + re.escape(country) + r'\b', '', rest_lower, flags=re.IGNORECASE).strip(', ').strip()
                            break
                personal_details['address'] = rest if rest else ''
        
        # Handle case where city field itself contains "City, Country" format (e.g., "Chennai, India")
        city_val = personal_details.get('city', '').strip()
        logging.debug(f"[CITY PARSE] Checking city: '{city_val}'")
        if city_val and ',' in city_val:
            import re
            parts = [p.strip() for p in city_val.split(',')]
            logging.debug(f"[CITY PARSE] Parts: {parts}")
            if len(parts) >= 2:
                potential_city = parts[0]
                potential_second = parts[1]
                logging.debug(f"[CITY PARSE] potential_city='{potential_city}', potential_second='{potential_second}'")
                # Check if second part is a country to ignore
                if potential_second.lower() in COUNTRIES_TO_IGNORE:
                    # It's "City, Country" format - keep only city
                    personal_details['city'] = potential_city
                    logging.debug(f"[CITY PARSE] Cleaned: '{city_val}' -> '{potential_city}' (ignored country: {potential_second})'")
                    logging.info(f"Cleaned city field: '{city_val}' -> '{potential_city}' (ignored country: {potential_second})'")
                    city_val = potential_city  # Update for state inference below
                else:
                    # It might be "City, State" format - use second as state if state is missing
                    state_val = personal_details.get('state', '').strip()
                    if not state_val or state_val.lower() == 'not specified':
                        personal_details['city'] = potential_city
                        personal_details['state'] = potential_second
                        logging.info(f"Split city field: '{city_val}' -> city='{potential_city}', state='{potential_second}'")
                        city_val = potential_city
        
        # Even if city was already set, ensure state is inferred from city_state_map if state is missing
        city_val = personal_details.get('city', '').strip()
        state_val = personal_details.get('state', '').strip()
        logging.debug(f"[ADDRESS DEBUG] Final check - city='{city_val}', state='{state_val}'")
        if city_val and city_val.lower() != 'not specified':
            if not state_val or state_val.lower() == 'not specified':
                city_lc = city_val.lower()
                logging.debug(f"[ADDRESS DEBUG] Looking up '{city_lc}' in city_state_map")
                if city_lc in city_state_map_local:
                    inferred_state, inferred_zip = city_state_map_local[city_lc]
                    personal_details['state'] = inferred_state
                    logging.info(f"Auto-filled state for city {city_val}: {inferred_state}")
                    # Also set zip if missing
                    zip_val = personal_details.get('zip', '').strip()
                    if (not zip_val or zip_val.lower() == 'not specified') and inferred_zip:
                        personal_details['zip'] = inferred_zip
                        logging.info(f"Auto-filled zip for city {city_val}: {inferred_zip}")
                else:
                    logging.debug(f"[ADDRESS DEBUG] City '{city_lc}' not found in city_state_map")
        
        # --- NEW: Fallback - Extract city from address if city is still empty ---
        city_val = personal_details.get('city', '').strip()
        if (not city_val or city_val.lower() == 'not specified') and address_val:
            # Try to find a known city name in the address
            address_lower = address_val.lower()
            found_city = None
            found_state = None
            found_zip = None
            # Check each known city in the address
            for known_city, (state, zipcode) in city_state_map_local.items():
                # Check for city name as a word in address (with word boundaries)
                import re
                # Match city name followed by optional hyphen/dash and digits (like "Mangalore-575002")
                pattern = r'\b' + re.escape(known_city) + r'(?:[-\s]*\d{5,6})?\b'
                if re.search(pattern, address_lower):
                    found_city = known_city.title()  # Capitalize properly
                    found_state = state
                    found_zip = zipcode
                    logging.info(f"[CITY EXTRACT] Found city '{found_city}' in address: '{address_val}'")
                    break
            
            if found_city:
                personal_details['city'] = found_city
                logging.info(f"Auto-filled city from address: {found_city}")
                if (not personal_details.get('state') or personal_details.get('state', '').lower() == 'not specified'):
                    personal_details['state'] = found_state
                    logging.info(f"Auto-filled state from address: {found_state}")
                if (not personal_details.get('zip') or personal_details.get('zip', '').lower() == 'not specified') and found_zip:
                    personal_details['zip'] = found_zip
                    logging.info(f"Auto-filled zip from address: {found_zip}")
                
                # --- CLEANUP: Remove city and zip from address field ---
                # Remove city (case insensitive)
                address_cleaned = re.sub(r'\b' + re.escape(found_city) + r'\b', '', address_val, flags=re.IGNORECASE)
                # Remove zip if present
                if found_zip:
                    address_cleaned = re.sub(r'\b' + re.escape(found_zip) + r'\b', '', address_cleaned)
                # Remove trailing/leading punctuation and whitespace
                address_cleaned = re.sub(r'[,.\-\s]+$', '', address_cleaned).strip()
                address_cleaned = re.sub(r'^[,.\-\s]+', '', address_cleaned).strip()
                # Remove double commas
                address_cleaned = re.sub(r',\s*,', ',', address_cleaned)
                
                personal_details['address'] = address_cleaned
                logging.info(f"Cleaned address field: '{address_val}' -> '{address_cleaned}'")
        
        logging.debug(f"[ADDRESS DEBUG] After processing - city='{personal_details.get('city', '')}', state='{personal_details.get('state', '')}', zip='{personal_details.get('zip', '')}'")
        
        # --- ENHANCED: Extract and remove pincode/zip from address field ---
        # This ensures any remaining pincodes in the address are properly extracted and removed
        address_val = personal_details.get('address', '').strip()
        zip_val = personal_details.get('zip', '').strip()
        
        if address_val:
            import re
            # Pattern to match pincodes: Indian (6 digits) or International (5 digits)
            # Matches formats like: 575002, -575002, 575002,, etc.
            pincode_pattern = r'[-,\s]*(\d{5,6})[-,\s]*'
            pincode_matches = re.findall(pincode_pattern, address_val)
            
            if pincode_matches:
                # Use the last pincode found (typically at the end of address)
                extracted_pincode = pincode_matches[-1]
                logging.info(f"[PINCODE EXTRACT] Found pincode '{extracted_pincode}' in address: '{address_val}'")
                
                # Set zip field if not already set
                if not zip_val or zip_val.lower() == 'not specified':
                    personal_details['zip'] = extracted_pincode
                    logging.info(f"[PINCODE EXTRACT] Auto-filled zip: {extracted_pincode}")
                
                # Remove ALL pincodes from address field
                address_cleaned = address_val
                for pincode in pincode_matches:
                    # Remove pincode with surrounding punctuation/whitespace
                    address_cleaned = re.sub(r'[-,\s]*\b' + re.escape(pincode) + r'\b[-,\s]*', ' ', address_cleaned)
                
                # Remove "pincode" labels (case-insensitive)
                address_cleaned = re.sub(r'\b(pincode|pin code|zip code|postal code|pin|zip)\b', ' ', address_cleaned, flags=re.IGNORECASE)
                
                # Clean up extra whitespace and punctuation
                address_cleaned = re.sub(r'\s+', ' ', address_cleaned)  # Multiple spaces to single
                address_cleaned = re.sub(r'[,\-\s]+$', '', address_cleaned)  # Trailing punctuation
                address_cleaned = re.sub(r'^[,\-\s]+', '', address_cleaned)  # Leading punctuation
                address_cleaned = re.sub(r',\s*,', ',', address_cleaned)  # Double commas
                address_cleaned = address_cleaned.strip()
                
                personal_details['address'] = address_cleaned
                logging.info(f"[PINCODE EXTRACT] Cleaned address: '{address_val}' -> '{address_cleaned}'")
        
        # --- ENHANCED: Remove city and state from address field ---
        # This ensures city and state are in their respective fields and not duplicated in address
        address_val = personal_details.get('address', '').strip()
        city_val = personal_details.get('city', '').strip()
        state_val = personal_details.get('state', '').strip()
        
        if address_val and (city_val or state_val):
            import re
            address_cleaned = address_val
            
            # Remove state from address (case-insensitive)
            if state_val and state_val.lower() != 'not specified':
                address_cleaned = re.sub(r'[-,\s]*\b' + re.escape(state_val) + r'\b[-,\s]*', ' ', address_cleaned, flags=re.IGNORECASE)
                logging.info(f"[ADDRESS CLEANUP] Removed state '{state_val}' from address")
            
            # Remove city from address (case-insensitive)
            if city_val and city_val.lower() != 'not specified':
                address_cleaned = re.sub(r'[-,\s]*\b' + re.escape(city_val) + r'\b[-,\s]*', ' ', address_cleaned, flags=re.IGNORECASE)
                logging.info(f"[ADDRESS CLEANUP] Removed city '{city_val}' from address")
            
            # Clean up extra whitespace and punctuation
            address_cleaned = re.sub(r'\s+', ' ', address_cleaned)  # Multiple spaces to single
            address_cleaned = re.sub(r'[,\-\s]+$', '', address_cleaned)  # Trailing punctuation
            address_cleaned = re.sub(r'^[,\-\s]+', '', address_cleaned)  # Leading punctuation
            address_cleaned = re.sub(r',\s*,+', ',', address_cleaned)  # Multiple commas
            address_cleaned = re.sub(r'\s*,\s*', ', ', address_cleaned)  # Normalize comma spacing
            address_cleaned = address_cleaned.strip()
            
            personal_details['address'] = address_cleaned
            logging.info(f"[ADDRESS CLEANUP] Final cleaned address: '{address_cleaned}'")
        
        logging.debug(f"[ADDRESS DEBUG] Final values - city='{personal_details.get('city', '')}', state='{personal_details.get('state', '')}', zip='{personal_details.get('zip', '')}', address='{personal_details.get('address', '')}'")
        
        # Collect skills from various sources
        all_skills = set()
        
        # 1. From key_skills/skills field
        if isinstance(key_skills, list):
            all_skills.update(s.strip() for s in key_skills if s and isinstance(s, str))
        elif isinstance(key_skills, str):
            all_skills.update(s.strip() for s in key_skills.split(',') if s.strip())
            
        # 2. From work experience descriptions
        for exp in work_experience:
            if not isinstance(exp, dict):
                continue
            if exp.get('description'):
                # Look for common skill indicators
                desc = exp.get('description', '').lower()
                if 'skills:' in desc or 'technologies:' in desc or 'tech stack:' in desc:
                    # Extract skills after the indicator
                    parts = desc.split(':', 1)
                    if len(parts) > 1:
                        skills_text = parts[1]
                        # Split by common delimiters
                        for skill in re.split(r'[,;•|\n]', skills_text):
                            skill = skill.strip()
                            if skill:
                                all_skills.add(skill)
                                
        # 3. From projects
        for project in projects:
            if not isinstance(project, dict):
                continue
            # Add technologies used in projects
            if project.get('technologies_used'):
                all_skills.update(s.strip() for s in project['technologies_used'] if s and isinstance(s, str))
            # Look for skills in project description
            if project.get('description'):
                desc = project.get('description', '').lower()
                if 'skills:' in desc or 'technologies:' in desc or 'tech stack:' in desc:
                    parts = desc.split(':', 1)
                    if len(parts) > 1:
                        skills_text = parts[1]
                        for skill in re.split(r'[,;•|\n]', skills_text):
                            skill = skill.strip()
                            if skill:
                                all_skills.add(skill)
                                
        # 4. From career objective
        if career_objective:
            obj = career_objective.lower()
            if 'skills:' in obj or 'technologies:' in obj or 'tech stack:' in obj:
                parts = obj.split(':', 1)
                if len(parts) > 1:
                    skills_text = parts[1]
                    for skill in re.split(r'[,;•|\n]', skills_text):
                        skill = skill.strip()
                        if skill:
                            all_skills.add(skill)
                            
        # Clean and validate all collected skills
        cleaned_skills = []
        for skill in all_skills:
            # Remove leading dashes, bullet points and clean up the skill
            skill = skill.replace('☐', '').strip().lstrip('-').strip()
            
            # Skip if skill is too long (likely a sentence/description)
            if len(skill) > 50:
                continue
                
            # Skip if skill has too many words (likely a sentence)
            if len(skill.split()) > 6:
                continue
                
            # Handle special case for "Soft Skills:" entries
            if skill.startswith('Soft Skills:'):
                # Split on dash and clean each part
                parts = skill.split('-')
                for part in parts:
                    part = part.strip()
                    if part and part != 'Soft Skills:' and len(part) <= 50:
                        cleaned_skills.append(part)
            elif skill:
                cleaned_skills.append(skill)
                
        # Remove any remaining dashes and clean up
        cleaned_skills = [s.strip().lstrip('-').strip() for s in cleaned_skills if s.strip()]
        # Deduplicate skills while preserving order (case-insensitive)
        seen_skills = set()
        deduped_skills = []
        for skill in cleaned_skills:
            skill_lower = skill.lower()
            if skill_lower not in seen_skills:
                deduped_skills.append(skill)
                seen_skills.add(skill_lower)
        # If no skills found, use 'Not specified'
        key_skills = deduped_skills if deduped_skills else ['Not specified']
        
        # Validate mandatory fields
        first_name = personal_details.get('first_name', '').strip()
        last_name = personal_details.get('last_name', '').strip()
        email = personal_details.get('email', '').strip()
        
        # If first_name/last_name are missing but 'name' field exists, split it
        if (not first_name or not last_name) and personal_details.get('name'):
            full_name = personal_details.get('name', '').strip()
            logging.info(f"[NAME SPLIT] Found 'name' field: '{full_name}', splitting into first_name/last_name")
            # Split the name
            name_parts = full_name.split()
            if len(name_parts) >= 2:
                # Remove common prefixes like "Ch.", "Mr.", "Ms.", "Dr."
                prefixes = ['ch.', 'mr.', 'ms.', 'mrs.', 'dr.', 'prof.']
                if name_parts[0].lower() in prefixes:
                    name_parts = name_parts[1:]  # Remove prefix
                
                if len(name_parts) >= 2:
                    first_name = name_parts[0]
                    last_name = ' '.join(name_parts[1:])
                    logging.info(f"[NAME SPLIT] Split into first_name='{first_name}', last_name='{last_name}'")
                    personal_details['first_name'] = first_name
                    personal_details['last_name'] = last_name
        
        # Filter out common section headers from names (case-insensitive)
        invalid_name_keywords = ['summary', 'profile', 'objective', 'resume', 'cv', 'experience', 'education', 'skills', 'professional', 'curriculum', 'vitae']
        if first_name.lower() in invalid_name_keywords:
            logging.warning(f"Filtered invalid first_name: '{first_name}' (section header)")
            first_name = ''
        if last_name.lower() in invalid_name_keywords:
            logging.warning(f"Filtered invalid last_name: '{last_name}' (section header)")
            last_name = ''
        
        # If last_name is empty, try to split first_name
        # BUT: Preserve single-letter last names (they are valid initials)
        if not last_name or len(last_name) == 0:
            if first_name and len(first_name.split()) > 1:
                parts = first_name.split()
                first_name = parts[0]
                last_name = ' '.join(parts[1:])
            else:
                # Only set to 'Not Specified' if truly empty
                last_name = 'Not Specified'
        
        # Log the name being used
        logging.debug(f"[NAME] Using first_name='{first_name}', last_name='{last_name}'")
        
        # If at least one of first_name, last_name, or email is present, add candidate
        if not first_name and not last_name and not email:
            error_msg = "All mandatory fields (first name, last name, email) are missing. Cannot add candidate."
            logging.error(error_msg)
            return False, error_msg
        # Fill missing mandatory fields with 'Not Specified' or unique dummy email
        if not first_name:
            first_name = 'Not Specified'
        if not last_name:
            last_name = 'Not Specified'
        if not email or email.lower() in ('not specified', 'none', 'n/a', ''):
            # Generate a unique dummy email
            email = f"noemail_{uuid.uuid4().hex[:8]}@noemail.local"
            logging.info(f"Generated dummy email for candidate: {email}")
        # Only require first_name, last_name, and email as mandatory fields
        # Skip duplicate check if email is a dummy value
        is_dummy_email = email.startswith('noemail_')
        if not is_dummy_email:
            logging.debug(f"[DUPLICATE CHECK] Checking for duplicate with email: {email}")
            cursor.execute("""
                SELECT c.candidate_id, c.first_name, c.last_name, c.email1, c.email2, c.date_created, c.date_modified,
                       u.first_name as owner_first_name, u.last_name as owner_last_name
                FROM candidate c
                LEFT JOIN user u ON c.owner = u.user_id
                WHERE c.email1 = %s OR c.email2 = %s
            """, (email, email))
            existing_candidate = cursor.fetchone()
            logging.debug(f"[DUPLICATE CHECK] Query result: {existing_candidate}")
            if existing_candidate:
                # Check if existing candidate is older than 3 months (90 days)
                date_created = existing_candidate[5]  # date_created field
                if date_created:
                    try:
                        # Handle different date formats
                        if isinstance(date_created, str):
                            for fmt in ['%Y-%m-%d %H:%M:%S', '%Y-%m-%d', '%Y/%m/%d %H:%M:%S', '%Y/%m/%d']:
                                try:
                                    candidate_date = datetime.datetime.strptime(date_created, fmt)
                                    break
                                except ValueError:
                                    continue
                        else:
                            candidate_date = date_created
                        
                        age_days = (datetime.datetime.now() - candidate_date).days
                        logging.info(f"[DUPLICATE CHECK] Candidate date_created: {date_created}, Age: {age_days} days, Threshold: 90 days")
                        
                        if age_days > 90:
                            logging.info(f"[DUPLICATE CHECK] Existing candidate is {age_days} days old (older than 90 days). Ignoring duplicate and proceeding to add to ATS.")
                            existing_candidate = None  # Reset to None to proceed with adding candidate
                        else:
                            logging.warning(f"Duplicate candidate detected for email: {email} (Age: {age_days} days, within 90 days). Skipping creation.")
                    except Exception as e:
                        logging.warning(f"[DUPLICATE CHECK] Error calculating candidate age: {e}. Treating as duplicate.")
                        logging.warning(f"Duplicate candidate detected for email: {email}. Skipping creation.")
                else:
                    logging.warning(f"Duplicate candidate detected for email: {email} (no date_created). Skipping creation.")
            
            if existing_candidate:
                
                # Send duplicate notification using DuplicateResumeTracker
                if DuplicateResumeTracker:
                    try:
                        tracker = DuplicateResumeTracker(
                            db_host='localhost',
                            db_user='atsadmin',
                            db_pass='admin123',
                            db_name='ats'
                        )
                        
                        # Build existing candidate dict
                        existing_candidate_dict = {
                            'candidate_id': existing_candidate[0],
                            'first_name': existing_candidate[1],
                            'last_name': existing_candidate[2],
                            'email1': existing_candidate[3],
                            'email2': existing_candidate[4],
                            'date_created': existing_candidate[5],
                            'date_modified': existing_candidate[6],
                            'owner_first_name': existing_candidate[7] if len(existing_candidate) > 7 else None,
                            'owner_last_name': existing_candidate[8] if len(existing_candidate) > 8 else None
                        }
                        
                        # Record duplicate and send notification
                        resume_name = f"{first_name}_{last_name}_resume"
                        
                        # Use sender_email for duplicate tracking (who sent it), not candidate email
                        tracking_email = sender_email if sender_email else "Unknown Sender"
                        duplicate_counter = tracker.record_duplicate(tracking_email, resume_name, existing_candidate_dict)
                        
                        if duplicate_counter:
                            # Use sender_email parameter if provided, otherwise "Unknown Sender"
                            notification_sender_email = sender_email if sender_email else "Unknown Sender"
                            tracker.send_duplicate_notification(
                                tracking_email,  # sender's email (who sent the resume)
                                resume_name, 
                                existing_candidate_dict, 
                                duplicate_counter, 
                                sender_email=notification_sender_email,  # sender's email
                                sender_name=sender_name  # sender's name
                            )
                            logging.info(f"Duplicate notification sent for candidate: {first_name} {last_name} (email: {email}), sender: {notification_sender_email}, counter: {duplicate_counter}")
                        else:
                            logging.error("Failed to record duplicate in database")
                    except Exception as e:
                        logging.error(f"Error sending duplicate notification: {e}")
                        logging.error(traceback.format_exc())
                else:
                    logging.warning("DuplicateResumeTracker not available - notification not sent")
                
                return False, f"Duplicate candidate detected for email: {email}"
            
        # Personal details validated
        logging.debug(f"Processing candidate: {first_name} {last_name} ({email})")

        # --- Auto-fill State and Zip from city-state map if city is present ---
        city_val = personal_details.get('city', '').strip()
        zip_val = personal_details.get('zip', '').strip()
        state_val = personal_details.get('state', '').strip()
        
        if city_val and city_val.lower() != 'not specified':
            try:
                import csv
                from pathlib import Path
                city_zip_map = {}
                city_state_map = {}
                csvp = Path('config') / 'city_state_map.csv'
                if csvp.exists():
                    with csvp.open(encoding="utf-8") as fh:
                        for r in csv.DictReader(fh):
                            c = (r.get("city") or "").strip().lower()
                            s = (r.get("state") or "").strip()
                            z = (r.get("zip") or "").strip()
                            if c:
                                if z: city_zip_map[c] = z
                                if s: city_state_map[c] = s
                
                city_lc = city_val.lower()
                
                # 1. Auto-fill Zip if missing (from city_state_map only - no LLM fallback to avoid blocking)
                if (not zip_val or zip_val.lower() == 'not specified'):
                    if city_lc in city_zip_map:
                        personal_details['zip'] = city_zip_map[city_lc]
                        logging.info(f"Auto-filled zip for city {city_val}: {city_zip_map[city_lc]}")

                # 2. Auto-fill State if missing (from city_state_map only - no LLM fallback to avoid blocking)
                if (not state_val or state_val.lower() == 'not specified'):
                    if city_lc in city_state_map:
                        personal_details['state'] = city_state_map[city_lc]
                        logging.info(f"Auto-filled state for city {city_val}: {city_state_map[city_lc]}")

            except Exception as e:
                logging.warning(f"Could not auto-fill details for city {city_val}: {e}")

        # List of extra fields as per ATS
        ats_extra_fields = [
            "Candidate LinkedIn URL:",
            "Bachelors Degree:",
            "Bachelors UniversityName:",
            "Bachelors Graduation Date:",
            "Bachelors Passing Percentage:",
            "Masters Degree:",
            "Masters UniversityName:",
            "Masters Graduation Date:",
            "Masters Passing Percentage:",
            "Total Experience:",
            "Relevant Experience:",
            "Current Project:",
            "Current Project Company Name:",
            "Current Project Start Date:",
            "Current Project Description:",
            "Previous Projects:",
            "Awards:"
        ]
        # Build the extra_fields dictionary dynamically
        extra_fields = {}
        # LinkedIn
        if personal_details.get("linkedin_url"):
            extra_fields["Candidate LinkedIn URL"] = personal_details["linkedin_url"]
        # Education (STRICT classification: never cross-populate)
        # We strictly classify entries as Bachelor-level or Master-level based on clear patterns.
        # If a level is not detected, we leave it blank (no fallback to first item).
        import re
        bachelor_patterns = [
            r"\bbachelor(?:'s|s)?\b",
            r"\bb\.\s*tech\b|\bbtech\b",
            r"\bb\.\s*e\b|\bbe\b",
            r"\bbsc\b|\bb\.\s*sc\b|\bb\.\s*s\b|\bbs\b",
            r"\bba\b|\bb\.\s*a\b",
            r"\bbca\b",
            r"\bbcom\b|\bb\.\s*com\b",
            r"\bbpharm\b|\bb\.\s*pharm\b",
            r"\bbarch\b|\bb\.\s*arch\b",
            r"\bbba\b|\bbbm\b|\bbbbm\b|\bbcs\b"
        ]
        master_patterns = [
            r"\bmaster(?:'s|s)?\b",
            r"\bmba\b",
            r"\bm\.\s*tech\b|\bmtech\b",
            r"\bm\.\s*e\.?\b|\bme\b",  # M.E or M.E. or standalone ME (filtered by _is_master logic)
            r"\bmsc\b|\bm\.\s*sc\b|\bm\.\s*s\b",
            r"\bma\b|\bm\.\s*a\b",
            r"\bmca\b",
            r"\bmcom\b|\bm\.\s*com\b",
            r"\bmpharm\b|\bm\.\s*pharm\b",
            r"\bmarch\b|\bm\.\s*arch\b",
            r"\bpgdm\b|\bpg\s*diploma\b|\bpost\s*graduate\b",
            r"\bmphil\b"
        ]

        def _is_bachelor(deg_text: str) -> bool:
            d = (deg_text or "").lower()
            if not d:
                return False
            # Exclude common non-degree schooling terms
            if any(x in d for x in ["intermediate", "higher secondary", "hsc", "ssc", "10th", "12th", "diploma"]):
                return False
            return any(re.search(p, d) for p in bachelor_patterns)

        def _is_master(deg_text: str) -> bool:
            d = (deg_text or "").lower()
            if not d:
                return False
            # Exclude common non-degree schooling terms
            if any(x in d for x in ["intermediate", "higher secondary", "hsc", "ssc", "10th", "12th"]):
                return False
            # If it's clearly a Bachelor's degree mentioning ME as field, don't treat as master
            if any(x in d for x in ["bachelor", "b.tech", "b.e", "b tech", "b e", "btech", "b sc", "bsc"]):
                return False
            return any(re.search(p, d) for p in master_patterns)

        bachelors = None
        masters = None
        for e in education_details:
            if not isinstance(e, dict):
                continue
            deg_txt = e.get("degree", "")
            if not bachelors and _is_bachelor(deg_txt):
                bachelors = e
            if not masters and _is_master(deg_txt):
                masters = e
        def _extract_perc(text):
            if not text: return ""
            # Handle formats like "GPA: 79.20%", "79.20%", "8.5 CGPA", etc.
            # Look for number followed by % or keyword, OR keyword followed by colon/space then number
            patterns = [
                r'(\d{1,3}(?:\.\d+)?)\s*%', # 79.20%
                r'(?:GPA|CGPA|Percentage)\s*[:\-\s]*\s*(\d{1,2}(?:\.\d+)?)', # GPA: 79.20
                r'(\d{1,2}(?:\.\d+)?)\s*(?:GPA|CGPA|Percentage)', # 8.5 CGPA
            ]
            for p in patterns:
                m = re.search(p, text, re.IGNORECASE)
                if m:
                    val = m.group(1)
                    # If it matched the % pattern, add it back for clarity
                    if '%' in m.group(0):
                        return f"{val}%"
                    return val
            return ""

        if bachelors:
            deg = bachelors.get("degree", "")
            inst = bachelors.get("institution", "")
            extra_fields["Bachelors Degree:"] = deg
            extra_fields["Bachelors UniversityName:"] = inst
            extra_fields["Bachelors Graduation Date:"] = bachelors.get("graduationYear", "")
            
            # Use explicit percentage or extract from degree/institution text
            perc = bachelors.get("passingPercentage", "") or _extract_perc(deg) or _extract_perc(inst)
            extra_fields["Bachelors Passing Percentage:"] = perc
            
            # Clean up degree if percentage was extracted from it
            if perc:
                # Remove the percentage and any surrounding parenthesis/keywords
                clean_deg = re.sub(rf'\s*[\(\[]?\s*(?:GPA|CGPA|Percentage)?\s*[:\-]?\s*{re.escape(perc)}\s*[\)\]]?\s*', ' ', deg, flags=re.IGNORECASE).strip()
                extra_fields["Bachelors Degree:"] = clean_deg

        # Masters mapping
        if masters:
            m_deg = masters.get("degree", "")
            m_inst = masters.get("institution", "")
            extra_fields["Masters Degree:"] = m_deg
            extra_fields["Masters UniversityName:"] = m_inst
            extra_fields["Masters Graduation Date:"] = masters.get("graduationYear", "")
            
            m_perc = masters.get("passingPercentage", "") or _extract_perc(m_deg) or _extract_perc(m_inst)
            extra_fields["Masters Passing Percentage:"] = m_perc
            
            if m_perc:
                clean_m_deg = re.sub(rf'\s*[\(\[]?\s*(?:GPA|CGPA|Percentage)?\s*[:\-]?\s*{re.escape(m_perc)}\s*[\)\]]?\s*', ' ', m_deg, flags=re.IGNORECASE).strip()
                extra_fields["Masters Degree:"] = clean_m_deg
        # Total Experience
        if total_experience:
            extra_fields["Total Experience:"] = total_experience
        
        # Relevant Experience will be populated after calculation below
        extra_fields["Relevant Experience:"] = ""


        # --- ENFORCE: Always calculate Total Experience with multiple validation attempts ---
        def calculate_experience_from_work_history(work_exp_list, attempt_num=1):
            """
            Calculate total experience from work experience with robust date parsing.
            Returns (total_years_str, calculation_details) tuple
            """
            import re, datetime
            logging.debug(f"[Total Experience A{attempt_num}] Calculating from work experience")
            
            periods = []
            skipped = []
            
            def parse_date(date_str):
                """Enhanced date parser with multiple format attempts"""
                if not date_str:
                    return None
                    
                date_str = str(date_str).strip()
                
                # Handle "Present", "Current", etc.
                if date_str.lower() in ['present', 'current', 'ongoing', 'till date', 'now']:
                    return datetime.datetime.now()
                
                # Normalize delimiters
                date_str = date_str.replace('/', '-').replace('.', '-')
                
                # Try various date formats
                formats_to_try = [
                    '%d-%b-%Y',      # 01-Jan-2020
                    '%d-%B-%Y',      # 01-January-2020
                    '%b-%Y',         # Jan-2020
                    '%B-%Y',         # January-2020
                    '%m-%Y',         # 01-2020
                    '%Y-%m-%d',      # 2020-01-01
                    '%Y-%m',         # 2020-01
                    '%Y',            # 2020
                ]
                
                for fmt in formats_to_try:
                    try:
                        return datetime.datetime.strptime(date_str, fmt)
                    except:
                        continue
                
                # Try with space separator
                date_str_space = date_str.replace('-', ' ')
                for fmt in ['%B %Y', '%b %Y', '%d %B %Y', '%d %b %Y']:
                    try:
                        return datetime.datetime.strptime(date_str_space, fmt)
                    except:
                        continue
                
                # Try to extract just year
                year_match = re.search(r'(\d{4})', date_str)
                if year_match:
                    try:
                        return datetime.datetime.strptime(year_match.group(1), '%Y')
                    except:
                        pass
                
                logging.debug(f"[Total Experience A{attempt_num}] Could not parse date: {date_str}")
                return None
            
            for idx, exp in enumerate(work_exp_list):
                if not isinstance(exp, dict):
                    continue
                # Skip training and internship entries
                title = str(exp.get('title', '')).lower()
                company = str(exp.get('company', '')).lower()
                description = str(exp.get('description', '')).lower()
                
                # Check if this is training/internship
                skip_keywords = ['training', 'intern', 'trainee', 'internship']
                if any(keyword in title for keyword in skip_keywords) or \
                   any(keyword in company for keyword in skip_keywords) or \
                   any(keyword in description for keyword in skip_keywords):
                    skipped.append(f"{exp.get('title', 'N/A')} at {exp.get('company', 'N/A')}")
                    logging.debug(f"[Total Experience A{attempt_num}] Skipping training/internship: {exp.get('title', '')} at {exp.get('company', '')}")
                    continue
                
                start = exp.get('startDate', '').strip()
                end = exp.get('endDate', '').strip()
                
                # Try parsing dates
                try:
                    if start:
                        start_dt = parse_date(start)
                        if start_dt:
                            # Parse end date - if missing or "Present", use current date
                            if end and end.lower() not in ['present', 'current', 'ongoing', 'till date', '']:
                                end_dt = parse_date(end)
                                if not end_dt:
                                    logging.debug(f"[Total Experience A{attempt_num}] End date parse failed, using current date")
                                    end_dt = datetime.datetime.now()
                            else:
                                end_dt = datetime.datetime.now()
                            
                            periods.append({
                                'start': start_dt,
                                'end': end_dt,
                                'title': exp.get('title', 'N/A'),
                                'company': exp.get('company', 'N/A'),
                                'start_str': start,
                                'end_str': end or 'Present'
                            })
                            logging.debug(f"[Total Experience A{attempt_num}] Added period: {exp.get('title', '')} ({start} to {end or 'Present'})")
                        else:
                            logging.debug(f"[Total Experience A{attempt_num}] Could not parse start date: {start}")
                except Exception as e:
                    logging.debug(f"[Total Experience A{attempt_num}] Error parsing dates: {e}")
            
            # Calculate total months
            # Sort periods by start date
            periods.sort(key=lambda x: x['start'])
            
            # Merge overlapping periods to avoid double counting
            merged_periods = []
            for period in periods:
                if not merged_periods:
                    merged_periods.append(period)
                else:
                    last_period = merged_periods[-1]
                    # Check for overlap (current start <= last end)
                    if period['start'] <= last_period['end']:
                        # Merge: extend end date if needed
                        if period['end'] > last_period['end']:
                            last_period['end'] = period['end']
                            last_period['end_str'] = period['end_str']
                            logging.debug(f"[Total Experience A{attempt_num}] Merged overlapping period")
                    else:
                        merged_periods.append(period)
            
            # Calculate total months from merged periods
            total_months = 0
            for period in merged_periods:
                months = (period['end'].year - period['start'].year) * 12 + (period['end'].month - period['start'].month)
                if months < 0:
                    logging.debug(f"[Total Experience A{attempt_num}] Negative duration detected, setting to 0")
                    months = 0
                total_months += months
                logging.debug(f"[Total Experience A{attempt_num}] {period['title']}: {months} months")
            
            if total_months > 0:
                # Convert months to years
                years = total_months / 12.0
                
                # Format as "X years" or "X.Y years" (1 decimal place)
                if years >= 1 and abs(years - int(years)) < 0.1:
                    result = f"{int(years)} years"
                else:
                    result = f"{years:.1f} years"
                
                details = {
                    'total_months': total_months,
                    'total_years': years,
                    'periods_count': len(periods),
                    'periods': periods,
                    'skipped': skipped
                }
                
                logging.debug(f"[Total Experience A{attempt_num}] Calculated: {result} ({total_months} months from {len(periods)} periods)")
                return result, details
            elif periods:
                logging.debug(f"[Total Experience A{attempt_num}] Periods found but total is 0 months")
                return "0 years", {'total_months': 0, 'periods_count': len(periods), 'periods': periods, 'skipped': skipped}
            else:
                logging.debug(f"[Total Experience A{attempt_num}] No valid periods found")
                return None, {'total_months': 0, 'periods_count': 0, 'periods': [], 'skipped': skipped}
        
        # Main logic: Try multiple methods and validate
        total_exp_val = None
        
        # Method 1: Check if already present in data
        if 'total_experience' in data and data['total_experience']:
            total_exp_val = data['total_experience']
            logging.debug(f"[Total Experience] Using provided value: {total_exp_val}")
        
        # Method 2: Try extracting from resume text
        if not total_exp_val:
            try:
                from get_mail1612 import extract_extra_fields_from_text
                resume_text = data.get('resume_text', '') or ''
                if resume_text:
                    extracted_fields = extract_extra_fields_from_text(resume_text)
                    if extracted_fields.get('Total Experience'):
                        total_exp_val = extracted_fields['Total Experience']
                        logging.debug(f"[Total Experience] Extracted from text: {total_exp_val}")
            except Exception as e:
                logging.debug(f"[Total Experience] Could not extract from resume text: {e}")
        
        # Method 3: Calculate from work_experience with validation
        if not total_exp_val and work_experience:
            # Attempt 1: Calculate
            calc1_result, calc1_details = calculate_experience_from_work_history(work_experience, attempt_num=1)
            
            if calc1_result:
                # Attempt 2: Verify by recalculating
                calc2_result, calc2_details = calculate_experience_from_work_history(work_experience, attempt_num=2)
                
                if calc1_result == calc2_result:
                    total_exp_val = calc1_result
                    logging.debug(f"[Total Experience] Validated: {total_exp_val} ({calc1_details['total_months']} months from {calc1_details['periods_count']} periods)")
                else:
                    logging.debug(f"[Total Experience] Mismatch: A1={calc1_result}, A2={calc2_result}")
                    
                    # Attempt 3: Third calculation to break the tie
                    calc3_result, calc3_details = calculate_experience_from_work_history(work_experience, attempt_num=3)
                    
                    # Use majority vote or the most common result
                    if calc3_result == calc1_result:
                        total_exp_val = calc1_result
                        logging.debug(f"[Total Experience] Using A1 & A3 match: {total_exp_val}")
                    elif calc3_result == calc2_result:
                        total_exp_val = calc2_result
                        logging.debug(f"[Total Experience] Using A2 & A3 match: {total_exp_val}")
                    else:
                        # All three different - use the first one and log warning
                        total_exp_val = calc1_result
                        logging.warning(f"[Total Experience] All calculations differ (A1={calc1_result}, A2={calc2_result}, A3={calc3_result}), using A1")
            else:
                logging.debug("[Total Experience] No valid experience calculated from work history")
        
        # Set the final value
        if total_exp_val:
            extra_fields["Total Experience:"] = total_exp_val
            # Set Relevant Experience to the same calculated value (which already excludes internships)
            extra_fields["Relevant Experience:"] = total_exp_val
            logging.info(f"Total Experience: {total_exp_val}")
            logging.info(f"Relevant Experience: {total_exp_val}")
        else:
            logging.debug("[Total Experience] Could not determine total experience from any method")

        # Log the enforced extra_fields for debugging
        logging.debug(f"Extra fields prepared: {list(extra_fields.keys())}")
        # Current Project (use the strictly classified current project from classify_projects_strictly)
        # This ensures we use the project with no endDate OR latest endDate, not just projects[0]
        current_project_obj = data.get('current_project')
        if current_project_obj:
            # Extract project details with all field name variations
            title = current_project_obj.get("title", "").strip()
            company = current_project_obj.get("company_name", "").strip() or current_project_obj.get("company", "").strip()
            start_date = current_project_obj.get("start_date", "").strip() or current_project_obj.get("startDate", "").strip()
            end_date = current_project_obj.get("end_date", "").strip() or current_project_obj.get("endDate", "").strip() or "Present"
            description = current_project_obj.get("description", "").strip()
            
            # Current Project field: Just the title (project name)
            if title:
                extra_fields["Current Project:"] = title
            
            # Current Project Company Name: Company where project is done
            if company:
                extra_fields["Current Project Company Name:"] = company
            
            # Current Project Start Date: When project started
            if start_date:
                extra_fields["Current Project Start Date:"] = start_date
            
            # Current Project Description: Full detailed description
            # Filter out generic placeholders like "Techno Functional"
            if description:
                description_lower = description.lower()
                generic_descriptions = ['techno functional', 'technical', 'functional', 'not specified', 'n/a', 'na']
                
                if description_lower not in generic_descriptions:
                    # Use the full description as-is
                    extra_fields["Current Project Description:"] = description
                else:
                    # If description is generic, try to build from other fields
                    logging.warning(f"Generic description detected: '{description}' - leaving empty for manual update")
                    extra_fields["Current Project Description:"] = ""
        # Previous Projects - titles only (NO descriptions)
        # Use the strictly classified previous_projects_titles string from classify_projects_strictly()
        previous_projects_titles = data.get('previous_projects_titles', '')
        if previous_projects_titles:
            extra_fields["Previous Projects:"] = previous_projects_titles
        # Awards
        if awards:
            awards_str = '\n'.join([f"{a.get('title', '')} ({a.get('date', '')}): {a.get('description', '')}" for a in awards])
            extra_fields["Awards:"] = awards_str
        
            # --- END ENFORCEMENT ---

            # Prepare candidate data with validation
        # Determine current employer: present working company from work_experience, else Not specified
        present_company = ''
        if work_experience and isinstance(work_experience, list):
            # Look for the most recent job with end_date as None, empty, or 'Present'
            for job in work_experience:
                if not isinstance(job, dict):
                    continue
                end = str(job.get('endDate') or job.get('end_date') or '').strip().lower()
                if not end or end in ('present', 'current', 'ongoing', 'till date'):
                    present_company = job.get('company', '').strip()
                    if present_company:
                        break
        if not present_company:
            present_company = 'Not specified'

        candidate_data = {
            'site_id': 1,
            'last_name': last_name,
            'first_name': first_name,
            'middle_name': personal_details.get('middle_name', '').strip() or '',
            'phone_home': personal_details.get('phone', '').strip() or 'Not specified',
            'phone_cell': personal_details.get('phone', '').strip() or 'Not specified',
            'phone_work': personal_details.get('phone_work', '').strip() or '',
            'address': personal_details.get('address', '').strip() or 'Not specified',
            'city': personal_details.get('city', '').strip() or 'Not specified',
            'state': personal_details.get('state', '').strip() or 'Not specified',
            'zip': personal_details.get('zip', '').strip() or 'Not specified',
            'source': 'Resume Parser',  # Always set source to Resume Parser
            'date_available': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),  # Set to current time if not specified
            'can_relocate': 1 if data.get('can_relocate') else 0,
            'notes': '\n'.join(misc_notes).strip() if misc_notes else 'No notes provided',
            'key_skills': ', '.join(key_skills).strip() if key_skills else 'Not specified',
            'current_employer': present_company,
            'entered_by': user_id or 1,  # Default to admin user if not specified
            'owner': user_id or 1,  # Default to admin user if not specified
            'date_created': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'date_modified': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'email1': email,
            'email2': personal_details.get('email2', '').strip() or '',
            'web_site': personal_details.get('web_site', '').strip() or '',
            'import_id': 0,
            'is_hot': 0,
            'eeo_ethnic_type_id': 0,
            'eeo_veteran_type_id': 0,
            'eeo_disability_status': '',
            'eeo_gender': '',
            'desired_pay': data.get('desired_pay', '').strip() or 'Not specified',
            'current_pay': data.get('current_pay', '').strip() or 'Not specified',
            'is_active': 1,
            'is_admin_hidden': 0,
            'best_time_to_call': 'Any time'  # Required field, setting default value
        }
        
        # Ensure all string fields have at least empty string
        for key in candidate_data:
            if candidate_data[key] is None:
                candidate_data[key] = ''
                
        # Additional validation and cleaning
        logging.info("Validating candidate data before insertion...")
        
        # Ensure string fields don't exceed database limits
        max_lengths = {
            'first_name': 64,
            'last_name': 64,
            'middle_name': 64,
            'phone_home': 32,
            'phone_cell': 32,
            'phone_work': 32,
            'address': 255,
            'city': 64,
            'state': 64,
            'zip': 16,
            'email1': 128,
            'email2': 128,
            'web_site': 255,
            'key_skills': 65535,  # TEXT field
            'notes': 65535,  # TEXT field
            'current_employer': 255,
            'desired_pay': 64,
            'current_pay': 64
        }
        
        for field, max_len in max_lengths.items():
            if field in candidate_data and candidate_data[field]:
                if len(str(candidate_data[field])) > max_len:
                    logging.warning(f"Field {field} exceeds max length {max_len}, truncating")
                    candidate_data[field] = str(candidate_data[field])[:max_len]
        
        # Ensure email is valid format
        if candidate_data['email1'] and candidate_data['email1'] != 'Not specified':
            if '@' not in candidate_data['email1']:
                logging.warning(f"Invalid email format: {candidate_data['email1']}, setting to Not specified")
                candidate_data['email1'] = 'Not specified'
        
        # Ensure phone numbers are properly formatted
        for phone_field in ['phone_home', 'phone_cell', 'phone_work']:
            if candidate_data[phone_field] and candidate_data[phone_field] != 'Not specified':
                # Remove any non-digit characters except + and -
                phone = re.sub(r'[^\d+\-]', '', str(candidate_data[phone_field]))
                if len(phone) < 7:  # Minimum reasonable phone length
                    logging.warning(f"Phone number too short: {candidate_data[phone_field]}, setting to Not specified")
                    candidate_data[phone_field] = 'Not specified'
                else:
                    candidate_data[phone_field] = phone
        
        logging.info("Data validation completed")
        
        # Insert candidate data
        logging.info(f"Inserting candidate: {first_name} {last_name} ({email})")
        
        # Set SQL mode to handle empty values
        cursor.execute("SET SESSION sql_mode = ''")
        
        # Insert candidate
        sql = """
        INSERT INTO candidate (
            site_id, last_name, first_name, middle_name, phone_home, phone_cell, phone_work, 
            address, city, state, zip, source, date_available, can_relocate, notes, key_skills, 
            current_employer, entered_by, owner, date_created, date_modified, email1, email2, 
            web_site, import_id, is_hot, eeo_ethnic_type_id, eeo_veteran_type_id, 
            eeo_disability_status, eeo_gender, desired_pay, current_pay, is_active, 
            is_admin_hidden, best_time_to_call
        ) VALUES (
            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 
            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
        )
        """
        params = tuple(candidate_data[field] for field in [
            'site_id', 'last_name', 'first_name', 'middle_name', 'phone_home', 'phone_cell', 
            'phone_work', 'address', 'city', 'state', 'zip', 'source', 'date_available', 
            'can_relocate', 'notes', 'key_skills', 'current_employer', 'entered_by', 'owner', 
            'date_created', 'date_modified', 'email1', 'email2', 'web_site', 'import_id', 
            'is_hot', 'eeo_ethnic_type_id', 'eeo_veteran_type_id', 'eeo_disability_status', 
            'eeo_gender', 'desired_pay', 'current_pay', 'is_active', 'is_admin_hidden', 
            'best_time_to_call'
        ])
        
        logging.debug("Executing SQL query:")
        logging.debug(f"SQL: {sql}")
        logging.debug(f"Parameters: {params}")
        # Removed per-parameter logging to reduce noise
        
        try:
            cursor.execute(sql, params)
            candidate_id = cursor.lastrowid
            logging.info(f"Successfully inserted candidate with ID: {candidate_id}")
            
            # Verify the insertion
            cursor.execute("SELECT * FROM candidate WHERE candidate_id = %s", (candidate_id,))
            result = cursor.fetchone()
            if not result:
                raise Exception("Candidate not found in database after insertion")
            
            # Add extra fields with validation
            logging.debug(f"Adding {len(extra_fields)} extra fields")
            extra_fields_success = True
            for field_name, value in extra_fields.items():
                if value and str(value).strip():
                    success = add_extra(cursor, candidate_id, field_name, value)
                    if not success:
                        logging.warning(f"Failed to add extra field: {field_name}")
                        extra_fields_success = False
            
            # Always add Q&A as an extra field if present
            if data.get('q_and_a_for_recruiters'):
                logging.debug("Adding Q & A for Recruiters as extra field")
                success = add_extra(cursor, candidate_id, 'Q & A for Recruiters', data['q_and_a_for_recruiters'])
                if not success:
                    logging.warning("Failed to add Q & A for Recruiters as extra field")
            
            # Commit transaction if everything succeeded
            conn.commit()
            logging.info("Transaction committed successfully")
            
            # --- Save awards and certifications in extra field 'Awards' ---
            def _format_award_cert(entry):
                if isinstance(entry, dict):
                    name = entry.get('name') or entry.get('title') or ''
                    date = entry.get('date', '')
                    desc = entry.get('description', '')
                    parts = [name.strip()]
                    if date:
                        parts.append(f"({date.strip()})")
                    if desc:
                        parts.append(f": {desc.strip()}")
                    return ' '.join([p for p in parts if p]).strip()
                return str(entry).strip()

            awards_val = ''
            if awards and isinstance(awards, list):
                awards_val = '\n'.join([_format_award_cert(a) for a in awards if a])
            elif awards:
                awards_val = _format_award_cert(awards)
            cert_val = ''
            if certifications and isinstance(certifications, list):
                cert_val = '\n'.join([_format_award_cert(c) for c in certifications if c])
            elif certifications:
                cert_val = _format_award_cert(certifications)
            awards_combined = awards_val
            if cert_val:
                if awards_combined:
                    awards_combined += '\n' + cert_val
                else:
                    awards_combined = cert_val
            if awards_combined:
                add_extra(cursor, candidate_id, 'Awards', awards_combined)

            return True, candidate_id
            
        except Exception as e:
            conn.rollback()
            logging.error(f"Candidate insert failed: {e}")
            logging.error(f"Error type: {type(e).__name__}")
            logging.error(f"Error details: {str(e)}")
            logging.error(traceback.format_exc())
            
            # Log additional database error information if available
            if hasattr(e, 'errno'):
                logging.error(f"Database error number: {e.errno}")
            if hasattr(e, 'sqlstate'):
                logging.error(f"SQL state: {e.sqlstate}")
            if hasattr(e, 'msg'):
                logging.error(f"Error message: {e.msg}")
            
            # Log the data that was being inserted
            logging.error("Data that failed to insert:")
            for key, value in candidate_data.items():
                logging.error(f"  {key}: {value}")
                
            return False, f"Database insertion error: {str(e)}"
            
    except Exception as e:
        if cursor:
            conn.rollback()
        error_msg = f"Exception in add_candidate: {str(e)}"
        logging.error(error_msg)
        logging.error(traceback.format_exc())
        return False, error_msg
        
    finally:
        if cursor:
            cursor.close()

    
@log_trace
def add_extra(cursor, data_item_id, field_name, value):
    """
    Add an extra field to the database
    Args:
        cursor: Database cursor
        data_item_id: The candidate ID
        field_name: Name of the extra field
        value: Value to store
    Returns:
        bool: True if successful, False otherwise
    """
    try:
        if not data_item_id:
            logging.error("No data_item_id provided for extra field")
            return False
            
        if not field_name:
            logging.error("No field_name provided for extra field")
            return False
            
        if value is None:
            value = ""

        # Clean and validate the value
        value = str(value)
        # Only skip if value is truly empty after stripping whitespace
        if field_name == "Total Experience":
            logging.info(f"[DEBUG] Inserting Total Experience: '{value}' (type: {type(value)})")
        if value.strip() == "":
            logging.info(f"Skipping empty field: {field_name}")
            return True

        logging.info(f"[DB EXTRA] Processing field: '{field_name}' with value: '{value}'")
        logging.debug(f"Adding extra field: {field_name}")
        
        # Check if field already exists
        cursor.execute("""
            SELECT extra_field_id 
            FROM extra_field 
            WHERE data_item_id = %s 
            AND field_name = %s
        """, (data_item_id, field_name))
        
        existing = cursor.fetchone()
        
        if existing:
            # Update existing field
            cursor.execute("""
                UPDATE extra_field 
                SET value = %s 
                WHERE data_item_id = %s 
                AND field_name = %s
            """, (value, data_item_id, field_name))
            logging.debug(f"Updated existing field: {field_name}")
        else:
            # Insert new field
            cursor.execute("""
                INSERT INTO extra_field (
                    data_item_id,
                    field_name,
                    value,
                    import_id,
                    site_id,
                    data_item_type
                ) VALUES (
                    %s, %s, %s, 0, 1, 100
                )
            """, (data_item_id, field_name, value))
            logging.debug(f"Inserted new field: {field_name}")
            
        return True
        
    except Exception as e:
        logging.error(f"Failed to add extra field {field_name}: {e}")
        logging.error(traceback.format_exc())
        return False
            
# Define a function to add an attachment to the database
@log_trace
def add_attachment(candidate_id, file_path, conn):
    """
    Add an attachment to the database and move it to ATS attachments directory
    """
    logging.debug(f"Adding attachment for candidate {candidate_id}")
    
    if not conn:
        logging.error("[ATTACHMENT] No database connection provided")
        return False
    
    try:
        # Check if file exists before proceeding
        if not os.path.exists(file_path):
            logging.error(f"[ATTACHMENT] File does not exist: {file_path}")
            return False
        # Get file details
        file_name = os.path.basename(file_path)
        file_size = os.path.getsize(file_path)
        file_type = mimetypes.guess_type(file_path)[0] or 'application/pdf'
        file_size_kb = round(file_size / 1024)
        
        # Calculate MD5 hash of the file
        file_md5 = calculate_md5sum(file_path)
        logging.debug(f"Attachment: {file_name} ({file_size_kb}KB, MD5: {file_md5})")
        
        cursor = conn.cursor(buffered=True)
        try:
            # Check if file already exists for this candidate
            cursor.execute("""
                SELECT attachment_id FROM attachment 
                WHERE data_item_id = %s 
                AND md5_sum = %s
            """, (candidate_id, file_md5))
            if cursor.fetchone():
                logging.warning(f"[ATTACHMENT] Duplicate found for candidate {candidate_id}: {file_name}")
                return False
            
            # Generate unique directory name for the attachment
            # Use OPENCATS_PATH global (set from process_json_files opencats_path param)
            # Falls back to the Windows XAMPP path if not set
            _ats_attach_base = os.path.join(
                OPENCATS_PATH.rstrip('/\\') if OPENCATS_PATH else r'C:\xampp\htdocs\ats',
                'attachments'
            )
            # Normalise to OS separators so os.path.join works on Windows
            _ats_attach_base = os.path.normpath(_ats_attach_base)
            directory_name = get_unique_directory(_ats_attach_base)
            
            # Create the full path for the attachment
            attachment_path = os.path.join(_ats_attach_base, directory_name, file_name)
            
            # Create directory if it doesn't exist
            os.makedirs(os.path.dirname(attachment_path), exist_ok=True)
            
            # Copy the file to the ATS attachments directory
            shutil.copy2(file_path, attachment_path)

            # --- Extract resume text for OpenCATS fulltext search ---
            resume_text = ''
            try:
                ext = os.path.splitext(file_path)[1].lower()
                if ext == '.pdf':
                    try:
                        import pdfplumber
                        with pdfplumber.open(file_path) as pdf:
                            resume_text = '\n'.join(page.extract_text() or '' for page in pdf.pages)
                    except Exception:
                        pass
                elif ext in ('.doc', '.docx'):
                    try:
                        import docx2txt
                        resume_text = docx2txt.process(file_path) or ''
                    except Exception:
                        try:
                            import subprocess
                            result = subprocess.run(['antiword', file_path], capture_output=True, text=True, timeout=10)
                            resume_text = result.stdout
                        except Exception:
                            pass
                if not resume_text.strip():
                    # Fallback: read raw bytes and decode leniently
                    with open(file_path, 'rb') as _f:
                        resume_text = _f.read().decode('utf-8', errors='ignore')
                resume_text = resume_text[:65000]  # MySQL TEXT max
            except Exception as _te:
                logging.warning(f"[ATTACHMENT] Could not extract text from {file_path}: {_te}")
                resume_text = ''
            
            # Start transaction
            conn.start_transaction()
            
            # Insert attachment record
            sql = """
                INSERT INTO attachment (
                    data_item_id,
                    data_item_type,
                    site_id,
                    title,
                    original_filename,
                    stored_filename,
                    content_type,
                    resume,
                    text,
                    date_created,
                    date_modified,
                    profile_image,
                    directory_name,
                    md5_sum,
                    file_size_kb
                ) VALUES (
                    %s, 100, %s, %s, %s, %s, %s, 1, %s, NOW(), NOW(), 0, %s, %s, %s
                )
            """
            values = (
                candidate_id,
                1,  # site_id
                file_name,
                file_name,
                file_name,
                file_type,
                resume_text,
                directory_name + '/',
                file_md5,
                file_size_kb
            )
            cursor.execute(sql, values)
            attachment_id = cursor.lastrowid
            logging.info(f"Attachment added successfully (ID: {attachment_id})")
            
            # Commit transaction
            conn.commit()

            return True
            
        except Exception as e:
            conn.rollback()
            logging.error(f"[ATTACHMENT] Error adding attachment: {str(e)}")
            logging.error(traceback.format_exc())
            return False
        finally:
            cursor.close()

    except Exception as e:
        logging.error(f"[ATTACHMENT] Error in add_attachment: {str(e)}")
        logging.error(traceback.format_exc())
        return False

# Define a function to get a unique directory name
@log_trace
def get_unique_directory(base_path):
    while True:
        md5 = hashlib.md5(os.urandom(16)).hexdigest()
        directory_path = os.path.join(base_path, md5)
        if not os.path.exists(directory_path):
            os.makedirs(directory_path)
            return md5

@log_trace
# Define a function to update the attachment path
def update_attachment_path(attachment_id, directory_name,conn_ats=""):
    try:
        cursor=conn_ats.cursor()
        directory_name=directory_name+"/"
        logging.info("Updating attachment path:="+str(attachment_id)+"directory_name= "+directory_name)
        logging.info("UPDATE attachment SET directory_name = %s WHERE attachment_id = %s")
        update_query = "UPDATE attachment SET directory_name = %s WHERE attachment_id = %s"
        cursor.execute(update_query, (directory_name, attachment_id))
        #connection.commit()
        
    except Exception as e:
        logging.error(f"Error updating attachment path: {str(e)}")
        logging.info(traceback.print_exc())

@log_trace
# Define a function to process the JSON files
def process_json_files(path, user_id=None, source=None, conn=None, opencats_path=None):
    """
    Process JSON files in the given path
    """
    global OPENCATS_PATH
    # Propagate the opencats_path to the module-level global so add_attachment() can use it
    if opencats_path:
        OPENCATS_PATH = opencats_path
    try:
        logging.debug("Starting process_json_files")
        json_files = glob.glob(os.path.join(path, '*.json'))
        logging.info(f"Processing {len(json_files)} JSON file(s)")
        
        if not json_files:
            logging.info("No JSON files found to process")
            return "Success"
            
        # Sort files by modification time (newest first)
        json_files.sort(key=lambda x: os.path.getmtime(x), reverse=True)
        latest_json = json_files[0]
        logging.debug(f"Processing: {os.path.basename(latest_json)}")
        
        # Move other files to processed directory
        processed_dir = os.path.join(path, 'processed')
        os.makedirs(processed_dir, exist_ok=True)
        
        # Sort files by modification time (newest first)
        json_files.sort(key=lambda x: os.path.getmtime(x), reverse=True)
        
        # Create processed directory
        processed_dir = os.path.join(path, 'processed')
        os.makedirs(processed_dir, exist_ok=True)
        
        results = []
        
        for json_file in json_files:
            logging.debug(f"Processing: {os.path.basename(json_file)}")
            try:
                # Read JSON file with robust encoding handling
                data = None
                try:
                    # First try UTF-8
                    with open(json_file, 'r', encoding='utf-8') as f:
                        data = json.load(f)
                except UnicodeDecodeError as e:
                    logging.warning(f"UTF-8 decode failed: {e}, trying alternative encodings")
                    # Try with different encodings if UTF-8 fails
                    encodings = ['latin-1', 'cp1252', 'iso-8859-1', 'utf-8-sig']
                    for encoding in encodings:
                        try:
                            with open(json_file, 'r', encoding=encoding) as f:
                                data = json.load(f)
                            break
                        except Exception:
                            continue
                    
                    if data is None:
                        raise Exception(f"Failed to decode JSON file {json_file} with any encoding")
                
                if data is None:
                    raise Exception("Failed to load JSON data from file")

                # Handle extra_field from get-mail.py and convert to q_and_a_for_recruiters format
                if data.get('extra_field') and not data.get('q_and_a_for_recruiters'):
                    logging.debug("Found extra_field with Q&A for recruiters")
                    extra_field_content = data['extra_field']
                    
                    # Check if extra_field contains Q&A for recruiters
                    if 'Q & A for Recruiters:' in extra_field_content:
                        data['q_and_a_for_recruiters'] = extra_field_content.strip()
                        logging.debug("Using extra_field as q_and_a_for_recruiters")
                    else:
                        logging.debug("Extra field found but doesn't contain Q&A for recruiters format")
                elif data.get('interview_questions') and not data.get('q_and_a_for_recruiters'):
                    logging.debug("Converting interview_questions to q_and_a_for_recruiters format")
                    interview_questions = data['interview_questions']
                    
                    # Convert the interview_questions array to the expected Q&A format
                    qa_text = convert_interview_questions_to_qa_format(interview_questions)
                    
                    if qa_text.strip():
                        data['q_and_a_for_recruiters'] = qa_text.strip()
                    else:
                        logging.debug("No valid Q&A found in interview_questions")
                elif data.get('interview_questions') and data.get('q_and_a_for_recruiters'):
                    logging.debug("Using existing q_and_a_for_recruiters")
                elif not data.get('extra_field') and not data.get('interview_questions') and not data.get('q_and_a_for_recruiters'):
                    logging.debug("No Q&A found in data, will generate using LLM or template")

                # Use LLM-powered Q&A if present, otherwise generate template Q&A
                if not data.get('q_and_a_for_recruiters'):
                    try:
                        logging.info("Attempting to generate Q&A using Hugging Face API...")
                        qa_llm = generate_dynamic_qa_ollama(data)
                        if qa_llm and qa_llm.strip():
                            data['q_and_a_for_recruiters'] = qa_llm
                            logging.info(f"LLM Q&A generated successfully: {len(qa_llm)} characters")
                        else:
                            logging.warning("LLM Q&A generation returned empty result, using template")
                            data['q_and_a_for_recruiters'] = generate_template_qa(data)
                            logging.info(f"Template Q&A generated and saved: {len(data['q_and_a_for_recruiters'])} characters")
                    except Exception as e:
                        logging.error(f"Error generating Q&A with LLM: {str(e)}")
                        logging.info("Falling back to template Q&A generation")
                        try:
                            data['q_and_a_for_recruiters'] = generate_template_qa(data)
                            logging.info(f"Template Q&A generated and saved: {len(data['q_and_a_for_recruiters'])} characters")
                        except Exception as template_error:
                            logging.error(f"Template Q&A generation also failed: {str(template_error)}")
                            logging.warning("Proceeding without Q&A generation - candidate will still be added to database")
                            data['q_and_a_for_recruiters'] = "Q&A generation failed - please review candidate manually"

                # Add candidate to database
                logging.debug(f"Attempting to add candidate from {json_file}")
                logging.debug(f"Candidate data keys: {list(data.keys())}")
                logging.debug(f"Personal details: {data.get('personal_details', {})}")
                
                # Extract sender_email and sender_name from data if available
                sender_email = data.get('sender_email', None)
                sender_name = data.get('sender_name', None)
                if sender_email:
                    logging.debug(f"Using sender email from JSON: {sender_email}")
                else:
                    logging.debug(f"No sender_email in JSON")
                if sender_name:
                    logging.debug(f"Using sender name from JSON: {sender_name}")
                else:
                    logging.debug(f"No sender_name in JSON")
                
                # --- LLM JSON schema correction and phone fix ---
                data = correct_llm_json_schema(data)
                if 'personal_details' in data and 'phone' in data['personal_details']:
                    data['personal_details']['phone'] = fix_phone_format(data['personal_details']['phone'])
                
                # --- Normalize name fields ---
                logging.debug(f"[NAME NORM] Before normalization: {data.get('personal_details', {})}")
                data = normalize_personal_name(data, logger=logging.getLogger(__name__))
                logging.debug(f"[NAME NORM] After normalization: {data.get('personal_details', {})}")
                success, result = add_candidate(data, source, user_id, conn, sender_email=sender_email, sender_name=sender_name)
                
                if not success:
                    # result contains the error message when success=False
                    # Check if it's a duplicate
                    if 'Duplicate candidate detected' in result:
                        # Extract email and get counter from duplicate tracker
                        email = data.get('personal_details', {}).get('email', '')
                        candidate_name = f"{data.get('personal_details', {}).get('first_name', '')} {data.get('personal_details', {}).get('last_name', '')}".strip()
                        logging.warning(f"❌ DUPLICATE: {candidate_name} ({email}) - Already exists in system")
                    else:
                        logging.error(f"❌ FAILED: Could not add candidate - {result}")
                    results.append(f"Error: {result}")
                    
                    # Move duplicate files to processed/duplicates folder to prevent reprocessing
                    try:
                        duplicates_dir = os.path.join(processed_dir, 'duplicates')
                        os.makedirs(duplicates_dir, exist_ok=True)
                        
                        # Move JSON file
                        shutil.move(json_file, os.path.join(duplicates_dir, os.path.basename(json_file)))
                        logging.debug(f"Moved duplicate JSON to processed/duplicates: {json_file}")
                        
                        # Move attachments if any
                        attachments = glob_attachments(path, os.path.basename(json_file))
                        for attachment in attachments:
                            try:
                                if os.path.exists(attachment):
                                    shutil.move(attachment, os.path.join(duplicates_dir, os.path.basename(attachment)))
                                    logging.debug(f"Moved duplicate attachment to processed/duplicates: {attachment}")
                            except Exception as e:
                                logging.error(f"Error moving duplicate attachment {attachment}: {str(e)}")
                    except Exception as e:
                        logging.error(f"Error moving duplicate files: {str(e)}")
                    
                    continue
                
                # result is candidate_id when success=True
                candidate_id = result
                candidate_name = f"{data.get('personal_details', {}).get('first_name', '')} {data.get('personal_details', {}).get('last_name', '')}".strip()
                email = data.get('personal_details', {}).get('email', '')
                logging.info(f"✅ SUCCESS: Added {candidate_name} ({email}) - ID: {candidate_id}")

                # ---------------------------------------------------------------
                # AI Resume Scoring → Misc. Notes
                # ---------------------------------------------------------------
                try:
                    logging.info(f"[SCORE] Starting resume evaluation for candidate ID {candidate_id}...")

                    def _score_with_timeout(data_arg, timeout_seconds=90):
                        """Run scoring with a hard timeout to prevent blocking the ATS pipeline."""
                        import threading as _threading
                        _result = {"report": ""}

                        def _run():
                            try:
                                _result["report"] = score_candidate_from_data(data_arg)
                            except Exception as _te:
                                logging.warning(f"[SCORE] Thread error: {_te}")

                        _thread = _threading.Thread(target=_run, daemon=True)
                        _thread.start()
                        _thread.join(timeout=timeout_seconds)

                        if _thread.is_alive():
                            logging.warning(f"[SCORE] Scoring timed out after {timeout_seconds}s — skipping")
                            return ""
                        return _result["report"]

                    score_report = _score_with_timeout(data, timeout_seconds=90)
                    if score_report:
                        _upd_cursor = conn.cursor()
                        try:
                            _upd_cursor.execute(
                                "UPDATE candidate SET notes = %s WHERE candidate_id = %s",
                                (score_report, candidate_id)
                            )
                            conn.commit()
                            logging.info(f"[SCORE] Score report saved to Misc. Notes for candidate ID {candidate_id}")
                        finally:
                            _upd_cursor.close()
                    else:
                        logging.warning(f"[SCORE] Empty score report for candidate ID {candidate_id} — notes left unchanged")
                except Exception as _sc_err:
                    logging.warning(f"[SCORE] Scoring failed for candidate {candidate_id}, skipping: {_sc_err}")
                # ---------------------------------------------------------------

                # Get attachments
                attachments = glob_attachments(path, os.path.basename(json_file))
                logging.debug(f"Found {len(attachments)} attachments for {json_file}: {attachments}")
                if not attachments:
                    logging.debug(f"No attachments found for candidate from {json_file}. Please verify that the resume file is present and named correctly. Expected base: {os.path.splitext(os.path.basename(json_file))[0]}")
                else:
                    for attachment in attachments:
                        if not os.path.exists(attachment):
                            logging.warning(f"Attachment file not found at expected path: {attachment}")
                # Add attachments
                for attachment in attachments:
                    try:
                        logging.debug(f"Adding attachment: {attachment}")
                        add_attachment(candidate_id, attachment, conn)
                    except Exception as e:
                        logging.error(f"Error adding attachment {attachment}: {str(e)}")
                        logging.error(traceback.format_exc())
                        continue
                
                # Move processed files to processed directory
                shutil.move(json_file, os.path.join(processed_dir, os.path.basename(json_file)))
                logging.debug(f"Moved {json_file} to processed directory")
                
                # Move attachments
                for attachment in attachments:
                    try:
                        shutil.move(attachment, os.path.join(processed_dir, os.path.basename(attachment)))
                        logging.debug(f"Moved attachment {attachment} to processed directory")
                    except Exception as e:
                        logging.error(f"Error moving attachment {attachment}: {str(e)}")
                        continue
                
                logging.info(f"Successfully processed {json_file}")
                results.append(f"Success: {json_file}")
                
            except Exception as e:
                error_msg = f"Error processing JSON file {json_file}: {str(e)}"
                logging.error(error_msg)
                logging.error(traceback.format_exc())
                results.append(f"Error: {json_file} - {str(e)}")
                continue
        
        return "\n".join(results) if results else "Success"
        
        return "\n".join(results)
        
    except Exception as e:
        error_msg = f"Error in process_json_files: {str(e)}\n{traceback.format_exc()}"
        logging.error(error_msg)
        return f"Error: {error_msg}"

@log_trace
# Define a function to glob attachments related to a JSON file
def glob_attachments(root, json_filename):
    """
    Find the attachment file that matches the JSON file's base name (robust, case-insensitive, partial match).
    """
    attachments = []
    base = os.path.splitext(json_filename)[0].lower()
    for fname in os.listdir(root):
        if fname.lower().startswith(base) and os.path.splitext(fname)[1].lower() in ('.pdf', '.docx', '.doc', '.rtf'):
            attachments.append(os.path.join(root, fname))
    return attachments

@log_trace
# Define a function to calculate the MD5 checksum of a file
def calculate_md5sum(file_path):
    md5 = hashlib.md5()
    with open(file_path, "rb") as file:
        while True:
            data = file.read(65536)
            if not data:
                break
            md5.update(data)
    return md5.hexdigest()

def extract_text_from_pdf(pdf_path):
    """Extract text from PDF file"""
    try:
        with open(pdf_path, 'rb') as file:
            reader = PyPDF2.PdfReader(file)
            text = ""
            for page in reader.pages:
                text += page.extract_text()
            return text
    except Exception as e:
        logging.error(f"Error extracting text from PDF {pdf_path}: {e}")
        return None

def extract_text_from_doc(file_path):
    """Extract text from .doc file using multiple methods: antiword, Word COM (Windows), textract"""
    try:
        logging.info(f"Extracting text from .doc file: {file_path}")
        # Normalize path (some systems may save with backslashes)
        norm_path = os.path.normpath(file_path)
        # If path doesn't exist, try replacing backslashes with forward slashes
        if not os.path.exists(norm_path):
            alt_path = file_path.replace('\\', '/')
            if os.path.exists(alt_path):
                norm_path = alt_path
            else:
                logging.warning(f"DOC file path does not exist: {file_path} - attempted {norm_path} and {alt_path}")
                return None

        # Method 1: Try antiword first (fast and reliable on Linux)
        try:
            result = subprocess.run(['antiword', norm_path], capture_output=True, text=True, check=True)
            if result.stdout:
                logging.info(f"Successfully extracted text from .doc file using antiword: {norm_path}")
                return result.stdout
            else:
                logging.warning(f"No text extracted from .doc file using antiword: {norm_path}")
        except FileNotFoundError as fnf:
            logging.warning(f"antiword not installed or not found: {fnf}")
        except subprocess.CalledProcessError as e:
            logging.warning(f"antiword failed on .doc file {norm_path}: {e.stderr}")

        # Method 2: Try Word COM (Windows only - requires Microsoft Word installed)
        if sys.platform == 'win32':
            try:
                import win32com.client
                logging.info(f"Attempting Word COM extraction for {norm_path}")
                
                # Convert to absolute path for Word COM
                abs_path = os.path.abspath(norm_path)
                
                # Create Word application object
                word = win32com.client.Dispatch("Word.Application")
                word.Visible = False
                word.DisplayAlerts = 0  # Disable alerts
                
                try:
                    # Open document
                    doc = word.Documents.Open(abs_path, ReadOnly=True)
                    
                    # Extract text from document
                    text = doc.Content.Text
                    
                    # Close document without saving
                    doc.Close(SaveChanges=False)
                    
                    if text and text.strip():
                        logging.info(f"Successfully extracted text from .doc using Word COM: {norm_path}")
                        return text
                    else:
                        logging.warning(f"No text extracted from .doc using Word COM: {norm_path}")
                finally:
                    # Always quit Word application
                    word.Quit()
                    
            except ImportError:
                logging.debug(f"pywin32 not installed - skipping Word COM extraction")
            except Exception as com_e:
                logging.warning(f"Word COM extraction failed for {norm_path}: {com_e}")

        # Method 3: Fallback to textract if available (can handle some .doc files)
        try:
            import textract
            logging.info(f"Attempting textract fallback for {norm_path}")
            txt = textract.process(norm_path)
            if isinstance(txt, bytes):
                txt = txt.decode('utf-8', errors='ignore')
            if txt and txt.strip():
                logging.info(f"Successfully extracted text from .doc using textract: {norm_path}")
                return txt
        except ImportError:
            logging.debug(f"textract not installed - skipping textract extraction")
        except Exception as tex_e:
            logging.debug(f"textract fallback failed for {norm_path}: {tex_e}")

        logging.error(f"All extraction methods failed for .doc file: {norm_path}")
        return None
    except Exception as e:
        logging.error(f"Error extracting text from .doc file {file_path}: {e}")
        logging.error(traceback.format_exc())
        return None

def extract_text_from_docx(file_path):
    """Extract text from .docx file"""
    try:
        logging.info(f"Extracting text from .docx file: {file_path}")
        doc = docx.Document(file_path)
        text = []
        for paragraph in doc.paragraphs:
            text.append(paragraph.text)
        return '\n'.join(text)
    except Exception as e:
        logging.error(f"Error extracting text from .docx file {file_path}: {e}")
        logging.error(traceback.format_exc())
        return None

def extract_text_from_resume(file_path):
    """Extract text from resume file based on its extension"""
    try:
        # Get the file extension and convert to lowercase
        file_extension = os.path.splitext(file_path)[1].lower()
        logging.info(f"Processing file: {file_path} with extension: {file_extension}")
        
        # Handle different file types
        if file_extension == '.pdf':
            logging.info(f"Processing PDF file: {file_path}")
            return extract_text_from_pdf(file_path)
        elif file_extension == '.doc':
            logging.info(f"Processing DOC file: {file_path}")
            return extract_text_from_doc(file_path)
        elif file_extension == '.docx':
            logging.info(f"Processing DOCX file: {file_path}")
            return extract_text_from_docx(file_path)
        else:
            logging.warning(f"Unsupported file type: {file_extension} for file: {file_path}")
            return None
    except Exception as e:
        logging.error(f"Error extracting text from {file_path}: {e}")
        logging.error(traceback.format_exc())
        return None

def extract_text_from_word(file_path):
    """Extract text from Word document (.doc or .docx)"""
    try:
        file_extension = os.path.splitext(file_path)[1].lower()
        logging.info(f"Extracting text from Word document: {file_path}")
        
        if file_extension == '.doc':
            return extract_text_from_doc(file_path)
        elif file_extension == '.docx':
            return extract_text_from_docx(file_path)
        else:
            logging.warning(f"Unsupported Word document type: {file_extension}")
            return None
    except Exception as e:
        logging.error(f"Error extracting text from Word document {file_path}: {e}")
        logging.error(traceback.format_exc())
        return None

def process_resume(file_path):
    """Process resume file and extract information"""
    try:
        logging.info(f"Starting to process resume: {file_path}")
        
        # Extract text from file
        text = extract_text_from_resume(file_path)
        if not text:
            logging.error(f"Failed to extract text from file: {file_path}")
            return None
            
        logging.info(f"Successfully extracted text from file: {file_path}")
        logging.debug(f"Extracted text: {text[:500]}...")  # Log first 500 chars for debugging
        
        # Extract information using regex patterns
        try:
            personal_details = extract_personal_details(text)
            logging.info(f"Extracted personal details: {personal_details}")
        except Exception as e:
            logging.error(f"Error extracting personal details: {e}")
            personal_details = {}
            
        try:
            education_details = extract_education_details(text)
            logging.info(f"Extracted education details: {education_details}")
        except Exception as e:
            logging.error(f"Error extracting education details: {e}")
            education_details = {}
            
        try:
            work_experience = extract_work_experience(text)
            logging.info(f"Extracted work experience: {work_experience}")
        except Exception as e:
            logging.error(f"Error extracting work experience: {e}")
            work_experience = []
            
        try:
            projects = extract_projects(text)
            logging.info(f"Extracted projects: {projects}")
        except Exception as e:
            logging.error(f"Error extracting projects: {e}")
            projects = []
            
        try:
            current_project = extract_current_project(text)
            logging.info(f"Extracted current project: {current_project}")
        except Exception as e:
            logging.error(f"Error extracting current project: {e}")
            current_project = {}
            
        try:
            key_skills = extract_key_skills(text)
            logging.info(f"Extracted key skills: {key_skills}")
        except Exception as e:
            logging.error(f"Error extracting key skills: {e}")
            key_skills = []
            
        try:
            misc_notes = extract_misc_notes(text)
            logging.info(f"Extracted misc notes: {misc_notes}")
        except Exception as e:
            logging.error(f"Error extracting misc notes: {e}")
            misc_notes = []
            
        try:
            total_experience = extract_total_experience(text)
            logging.info(f"Extracted total experience: {total_experience}")
        except Exception as e:
            logging.error(f"Error extracting total experience: {e}")
            total_experience = ''
            
        try:
            career_objective = extract_career_objective(text)
            logging.info(f"Extracted career objective: {career_objective}")
        except Exception as e:
            logging.error(f"Error extracting career objective: {e}")
            career_objective = ''
            
        try:
            workshops = extract_workshops(text)
            logging.info(f"Extracted workshops: {workshops}")
        except Exception as e:
            logging.error(f"Error extracting workshops: {e}")
            workshops = []
            
        try:
            other_activities = extract_other_activities(text)
            logging.info(f"Extracted other activities: {other_activities}")
        except Exception as e:
            logging.error(f"Error extracting other activities: {e}")
            other_activities = []
            
        try:
            declaration = extract_declaration(text)
            logging.info(f"Extracted declaration: {declaration}")
        except Exception as e:
            logging.error(f"Error extracting declaration: {e}")
            declaration = ''
        
        # Create JSON structure
        data = {
            'personal_details': personal_details,
            'education_details': education_details,
            'relevant_experience': work_experience,
            'projects': projects,
            'current_project': current_project,
            'key_skills': key_skills,
            'misc_notes': misc_notes,
            'total_experience': total_experience,
            'career_objective': career_objective,
            'workshops': workshops,
            'other_activities': other_activities,
            'declaration': declaration,
            'can_relocate': True,
            'date_available': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),  # Set to current time if not specified
            'current_employer': '',
            'current_pay': '',
            'desired_pay': '',
            'awards': ''
        }
        
        # Validate required fields
        if not personal_details.get('first_name'):
            logging.error("First name is missing from personal details")
            return None
        if not personal_details.get('email'):
            logging.error("Email is missing from personal details")
            return None
            
        logging.info(f"Successfully processed resume: {file_path}")
        return data
        
    except Exception as e:
        logging.error(f"Error processing resume {file_path}: {e}")
        logging.error(traceback.format_exc())
        return None

def process_resume_files():
    """Process all resume files in the downloaded directory"""
    try:
        # Get list of resume files
        resume_files = []
        for ext in ['.pdf', '.doc', '.docx']:
            resume_files.extend(glob.glob(os.path.join(DOWNLOAD_DIR, f"*{ext}")))
        
        logging.info(f"Found {len(resume_files)} resume files to process")
        
        for resume_file in resume_files:
            try:
                logging.info(f"Processing resume: {resume_file}")
                
                # Process resume and get data
                data = process_resume(resume_file)
                if not data:
                    logging.error(f"Failed to process resume: {resume_file}")
                    continue
                
                # Save data to JSON file
                json_file = os.path.splitext(resume_file)[0] + '.json'
                with open(json_file, 'w') as f:
                    json.dump(data, f, indent=4)
                logging.info(f"Saved JSON file: {json_file}")
                
            except Exception as e:
                logging.error(f"Error processing resume {resume_file}: {e}")
                logging.error(traceback.format_exc())
                continue
        
        return "Success"
        
    except Exception as e:
        error_msg = f"Error in process_resume_files: {str(e)}"
        logging.error(error_msg)
        logging.error(traceback.format_exc())
        return f"Error: {error_msg}"

def main():
    """Main function to process resumes and add candidates"""
    try:
        # Process resume files
        result = process_resume_files()
        if result.startswith("Error"):
            logging.error(result)
            return
            
        # Connect to database
        conn = mysql.connector.connect(**DB_CONFIG)
        if not conn.is_connected():
            logging.error("Failed to connect to database")
            return
            
        # Process JSON files - use the correct path
        result = process_json_files(DOWNLOAD_DIR, 1, "Resume Parser", conn)
        if result.startswith("Error"):
            logging.error(result)
            return
            
        logging.info("Successfully processed all files")
        
    except Exception as e:
        logging.error(f"Error in main: {e}")
        logging.error(traceback.format_exc())
        
    finally:
        if 'conn' in locals() and conn.is_connected():
            conn.close()

if __name__ == "__main__":
    main()

def extract_name_from_header(lines):
    ignore_headers = {"PROFESSIONALSUMMARY", "RESUME", "CURRICULUM VITAE", "PROFILE", "BIO DATA"}
    for line in lines[:10]:  # Check the first 10 lines for a name
        clean = line.strip()
        if clean and clean.upper() == clean and clean.replace(" ", "").isalpha() and clean not in ignore_headers:
            words = clean.split()
            if len(words) >= 2:
                return words[0].title(), " ".join(w.title() for w in words[1:])
    return "", ""

# In your fallback extraction logic, after the usual name extraction:
# ... existing code ...
    lines = file_text.split('\n')
    first_name, last_name = extract_name_from_lines(lines)
    if not first_name:
        # Try header-based extraction
        first_name, last_name = extract_name_from_header(lines)
# ... existing code ...

def convert_interview_questions_to_qa_format(interview_questions):
    """
    Convert interview_questions array from get-mail.py to q_and_a_for_recruiters format
    """
    if not interview_questions or not isinstance(interview_questions, list):
        return ""
    
    qa_text = ""
    for i, qa in enumerate(interview_questions, 1):
        if not isinstance(qa, dict):
            continue
            
        question = qa.get('question', '').strip()
        answer = qa.get('answer', '').strip()
        qa_type = qa.get('type', '').strip()
        
        if question and answer:
            # Add type header if it's different from the previous one
            if qa_type and (i == 1 or qa_type != getattr(convert_interview_questions_to_qa_format, 'last_type', '')):
                if i > 1:
                    qa_text += "\n\n"
                qa_text += f"{qa_type} Q&A:\n\n"
                convert_interview_questions_to_qa_format.last_type = qa_type
            
            qa_text += f"Q: {question}\n"
            qa_text += f"A: {answer}\n\n"

    return qa_text.strip()

def merge_chunked_fields(chunked_jsons):
    merged = {
        'education_details': [],
        'projects': [],
        'work_experience': [],
        'certifications': [],
        'awards': [],
        'volunteer_work': [],
        'skills': [],
        'personal_details': {},
    }
    for chunk in chunked_jsons:
        if not isinstance(chunk, dict):
            continue
        for field in ['education_details', 'projects', 'work_experience', 'certifications', 'awards', 'volunteer_work', 'skills']:
            vals = chunk.get(field, [])
            if isinstance(vals, list):
                for v in vals:
                    if v:
                        merged[field].append(v)
        if not merged['personal_details'] and chunk.get('personal_details'):
            merged['personal_details'] = chunk['personal_details']
    return merged

# Example usage after chunked LLM extraction:
# Suppose you have a list of chunked LLM results: all_chunked_jsons
# final_output = merge_chunked_fields(all_chunked_jsons)
# Use final_output for all downstream processing, saving, or ATS integration
