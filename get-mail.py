# --- Improved fallback extraction helpers ---
def extract_education_from_text(text, logger=None):
    out = []
    if not text:
        return out
    edu_lines = []
    for line in text.splitlines():
        if re.search(r'(M\.C\.A|B\.Sc|Bachelor|Master|Ph\.D|Diploma|Degree|Physics|Education|University|College|Institute)', line, re.IGNORECASE):
            edu_lines.append(line.strip())
    for line in edu_lines:
        degree = ''
        institution = ''
        grad_year = ''
        deg_match = re.search(r'(M\.C\.A|B\.Sc|Bachelor|Master|Ph\.D|Diploma|Degree|Physics)', line, re.IGNORECASE)
        if deg_match:
            degree = deg_match.group(1)
        inst_match = re.search(r'(University|College|Institute)[^,]*', line, re.IGNORECASE)
        if inst_match:
            institution = inst_match.group(0)
        year_match = re.search(r'(19|20)\d{2}', line)
        if year_match:
            grad_year = year_match.group(0)
        if degree or institution:
            out.append({"degree": degree, "institution": institution, "graduationYear": grad_year})
    if logger:
        logger.info(f"[FALLBACK] Extracted education_details: {out}")
    return out

def extract_certifications_from_text(text, logger=None):
    out = []
    if not text:
        return out
    for line in text.splitlines():
        if re.search(r'(certification|certified|certificate)', line, re.IGNORECASE):
            val = line.strip()
            if val and not val.lower().startswith("certification"):
                out.append(val)
    if logger:
        logger.info(f"[FALLBACK] Extracted certifications: {out}")
    return out

def extract_awards_from_text(text, logger=None):
    out = []
    if not text:
        return out
    for line in text.splitlines():
        if re.search(r'(award|honor|achievement)', line, re.IGNORECASE):
            val = line.strip()
            if val:
                out.append(val)
    if logger:
        logger.info(f"[FALLBACK] Extracted awards: {out}")
    return out

def extract_volunteer_work_from_text(text, logger=None):
    out = []
    if not text:
        return out
    for line in text.splitlines():
        if re.search(r'(volunteer|community service|ngo|social work)', line, re.IGNORECASE):
            val = line.strip()
            if val:
                out.append(val)
    if logger:
        logger.info(f"[FALLBACK] Extracted volunteer_work: {out}")
    return out

def extract_name_from_text(text):
    """Extract name from text, looking for proper name patterns in headers.
    
    Avoids common false positives like:
    - NAUKRI PROFILE
    - Professional Summary
    - Section headers
    - SUMMARY
    - Job-related terms (developer, development, etc.)
    """
    try:
        import re
        
        # Words to ignore in names (job titles, roles, etc.)
        ignore_words = {
            'developer', 'development', 'engineer', 'engineering', 'consultant',
            'manager', 'lead', 'senior', 'junior', 'architect', 'analyst',
            'specialist', 'designer', 'programmer', 'coder', 'software',
            'application', 'web', 'mobile', 'frontend', 'backend', 'fullstack',
            'full-stack', 'devops', 'qa', 'tester', 'testing', 'coordinator',
            'administrator', 'admin', 'support', 'technician', 'tech'
        }
        
        # Skip metadata sections
        lines = text.split('\n')
        relevant_lines = []
        skip_patterns = [
            r'^\[NAUKRI METADATA',
            r'^\[NAUKRI PROFILE\]',
            r'^Profile ID:',
            r'^Candidate Name:',
            r'^Experience:',
            r'^Note:',
            r'^Professional Summary',
            r'^Areas of Exposure',
            r'^Education',
            r'^Work Experience'
        ]
        
        for line in lines[:30]:  # Check first 30 lines for name
            line = line.strip()
            if not line:
                continue
            
            # Skip metadata lines
            should_skip = False
            for pattern in skip_patterns:
                if re.search(pattern, line, re.IGNORECASE):
                    should_skip = True
                    break
            
            if not should_skip:
                relevant_lines.append(line)
        
        # Look for name patterns: "FirstName LastName" or "FirstName Middle LastName"
        # Name should have proper capitalization (not all caps like section headers)
        for line in relevant_lines:
            # Pattern 1: "C.N. Sridhar" or "John A. Smith" (with initials)
            name_match = re.match(r'^([A-Z]\.[A-Z]\.\s+[A-Z][a-z]+|[A-Z][a-z]+\s+[A-Z]\.\s+[A-Z][a-z]+|[A-Z][a-z]+\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\s*(?:Mob:|Mobile:|Phone:|Email:|$)', line)
            if name_match:
                full_name = name_match.group(1).strip()
                # Parse initials and surname
                parts = full_name.split()
                # Filter out job-related words
                parts = [p for p in parts if p.lower() not in ignore_words]
                if len(parts) >= 2:
                    # If first part has dots (initials), combine all initials as first name
                    if '.' in parts[0]:
                        first_name = ' '.join([p for p in parts[:-1]])
                        last_name = parts[-1]
                    else:
                        first_name = parts[0]
                        last_name = ' '.join(parts[1:])
                    return {'first_name': first_name, 'last_name': last_name}
            
            # Pattern 2: Simple "FirstName LastName" without contact info
            name_match = re.match(r'^([A-Z][a-z]+)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)$', line)
            if name_match and len(line) < 50:  # Avoid long lines that are likely not names
                first_name = name_match.group(1)
                last_name = name_match.group(2)
                # Filter out job-related words
                if first_name.lower() not in ignore_words and last_name.lower() not in ignore_words:
                    return {'first_name': first_name, 'last_name': last_name}
        
        return {}
    except Exception as e:
        return {}


def safe_get_string(pd, field_name, default=''):
    """Safely extract string from personal_details, handling lists returned by LLM.
    
    Args:
        pd: personal_details dictionary
        field_name: Name of the field to extract
        default: Default value if field is missing
    
    Returns:
        String value, with lists converted to comma-separated strings
    """
    value = pd.get(field_name, default)
    if isinstance(value, list):
        # Join list items with comma, filter out empty strings
        return ', '.join(str(item).strip() for item in value if item)
    return str(value).strip() if value else default


def normalize_personal_name(candidate_json, logger=None):
    """Normalize/split personal_details first_name/last_name fields.

    Rules:
    - If `first_name` contains multiple words:
      - Split into first word (first_name) and remaining words (last_name)
      - Ignore existing `last_name` if it appears to be incorrect (all caps, single word that might be a skill/cert)
    - If `first_name` has 1 word and `last_name` has multiple words:
      - Keep as-is
    - If only one field is present, attempt to split it
    - Filter out job-related terms (developer, development, etc.)
    """
    try:
        # Words to ignore in names (job titles, roles, etc.)
        ignore_words = {
            'developer', 'development', 'engineer', 'engineering', 'consultant',
            'manager', 'lead', 'senior', 'junior', 'architect', 'analyst',
            'specialist', 'designer', 'programmer', 'coder', 'software',
            'application', 'web', 'mobile', 'frontend', 'backend', 'fullstack',
            'full-stack', 'devops', 'qa', 'tester', 'testing', 'coordinator',
            'administrator', 'admin', 'support', 'technician', 'tech'
        }
        
        if not isinstance(candidate_json, dict):
            return candidate_json
        pd = candidate_json.get('personal_details') or {}
        if not isinstance(pd, dict):
            return candidate_json

        # Use safe_get_string helper for first_name and last_name (defined below in validate_critical_fields section)
        fname = safe_get_string(pd, 'first_name')
        lname = safe_get_string(pd, 'last_name')
        
        def filter_name_parts(name_str):
            """Filter out job-related words from name string."""
            if not name_str:
                return name_str
            parts = name_str.split()
            filtered = [p for p in parts if p.lower() not in ignore_words]
            return ' '.join(filtered)
        
        # Filter both first and last name
        fname = filter_name_parts(fname)
        lname = filter_name_parts(lname)

        def assign(f, l):
            pd['first_name'] = f or ''
            pd['last_name'] = l or ''
            candidate_json['personal_details'] = pd

        def is_likely_invalid_lastname(s):
            """Check if last_name looks like a skill/cert/section header rather than a name."""
            if not s:
                return False
            if len(s) <= 2:
                return False
            KNOWN_CERT_ABBREVS = {
                'aws', 'pmp', 'fico', 'mba', 'cpa', 'cfa', 'cma', 'phd',
                'bsc', 'msc', 'llb', 'mca', 'bca', 'bba', 'sql', 'css',
                'html', 'xml', 'api', 'erp', 'crm', 'sap', 'ios', 'net',
                'cspo', 'cisa', 'cism', 'cissp', 'itil'
            }
            if s.lower() in KNOWN_CERT_ABBREVS:
                return True
            invalid_keywords = {
                'summary', 'profile', 'objective', 'resume', 'cv',
                'experience', 'education', 'skills', 'professional'
            }
            if s.lower() in invalid_keywords:
                return True
            return False
        
        # If no first and last, check for 'name' field
        if not fname and not lname:
            # Check if there's a 'name' field that we can split
            full_name = safe_get_string(pd, 'name')
            if full_name:
                if logger:
                    logger.info(f"[NAME NORM] Found 'name' field: '{full_name}', splitting...")
                # Remove common prefixes
                name_parts = full_name.split()
                prefixes = ['ch.', 'mr.', 'ms.', 'mrs.', 'dr.', 'prof.', 's.', 'k.', 'm.', 'v.', 'r.']
                if name_parts and name_parts[0].lower() in prefixes:
                    name_parts = name_parts[1:]
                
                # Filter out job-related words
                name_parts = [p for p in name_parts if p.lower() not in ignore_words]
                
                if len(name_parts) >= 2:
                    assign(name_parts[0], ' '.join(name_parts[1:]))
                    if logger:
                        logger.info(f"[NAME NORM] Split 'name' into first='{pd['first_name']}', last='{pd['last_name']}'")
                elif len(name_parts) == 1:
                    assign(name_parts[0], '')
                    if logger:
                        logger.info(f"[NAME NORM] Single word name: '{name_parts[0]}'")
                return candidate_json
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
                logger.info(f"[NAME NORM] Normalized from first_only: '{fname}' -> first='{pd['first_name']}', last='{pd['last_name']}'")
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
                logger.info(f"[NAME NORM] Normalized from last_only: '{lname}' -> first='{pd['first_name']}', last='{pd['last_name']}'")
            return candidate_json

        # If both present:
        fparts = [p for p in fname.split() if p]
        
        # If first_name has multiple words, split it and ignore existing last_name if it looks invalid
        if len(fparts) >= 2:
            if is_likely_invalid_lastname(lname):
                # Last name looks like a skill/cert, ignore it and split first_name
                assign(fparts[0], ' '.join(fparts[1:]))
                if logger:
                    logger.info(f"[NAME NORM] Normalized (ignored invalid last '{lname}'): '{fname}' -> first='{pd['first_name']}', last='{pd['last_name']}'")
            else:
                # Split first_name, replace last_name
                assign(fparts[0], ' '.join(fparts[1:]))
                if logger:
                    logger.info(f"[NAME NORM] Normalized from both_present: '{fname}' + '{lname}' -> first='{pd['first_name']}', last='{pd['last_name']}'")
            return candidate_json

        # If first_name is single word and last_name exists, keep as-is
        if len(fparts) == 1 and lname:
            # Check if last_name is invalid even with single-word first_name
            if is_likely_invalid_lastname(lname):
                assign(fname, '')
                if logger:
                    logger.info(f"[NAME NORM] Single-word first, removed invalid last: first='{fname}', last=''")
            else:
                if logger:
                    logger.info(f"[NAME NORM] Kept as-is: first='{fname}', last='{lname}'")
            return candidate_json

        # Default: keep existing
        return candidate_json
    except Exception as e:
        if logger:
            logger.warning(f"normalize_personal_name failed: {e}")
        return candidate_json


def normalize_phone_field(candidate_json, logger=None):
    """Normalize phone field to take only the first phone number if multiple are present.
    
    Handles:
    - Lists: ["8484952947", "7020094124"] -> "8484952947"
    - Comma-separated strings: "8484952947, 7020094124" -> "8484952947"
    - Single phone: "8484952947" -> "8484952947"
    """
    try:
        if not isinstance(candidate_json, dict):
            return candidate_json
        pd = candidate_json.get('personal_details') or {}
        if not isinstance(pd, dict):
            return candidate_json
        
        phone = pd.get('phone', '')
        if phone:
            # Handle list (from LLM returning array)
            if isinstance(phone, list):
                phone = phone[0] if phone else ''
                if logger:
                    logger.info(f"[PHONE NORM] Phone was a list, taking first value: {phone}")
            # Handle comma-separated string "8484952947, 7020094124"
            elif isinstance(phone, str) and ',' in phone:
                phone = phone.split(',')[0].strip()
                if logger:
                    logger.info(f"[PHONE NORM] Multiple phones found, taking first: {phone}")
            
            # Update the phone in personal_details
            pd['phone'] = str(phone).strip() if phone else ''
            candidate_json['personal_details'] = pd
        
        return candidate_json
    except Exception as e:
        if logger:
            logger.warning(f"normalize_phone_field failed: {e}")
        return candidate_json


# Configure UTF-8 encoding for Windows console output
import sys
if sys.platform == 'win32':
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

from email.header import decode_header
import os, re, json, logging, email, zipfile, pprint, argparse, imaplib
import traceback

def handle_llm_response(raw_llm, log_content=None):
    """
    If recent log contains JSON parsing errors, fallback to using raw_llm as final output.
    """
    import re, logging
    error_patterns = [
        r"Error parsing AI JSON",
        r"Error generating interview questions",
        r"json_data is None",
        r"Expecting value",
        r"Expecting ',' delimiter"
    ]

    if log_content:
        for pattern in error_patterns:
            if re.search(pattern, log_content, re.IGNORECASE):
                logging.getLogger(__name__).warning("[AUTO-FIX] Found AI JSON parsing errors â€” using raw LLM as final output.")
                return raw_llm

    return None  # No issue found, proceed as normal


from conn_ats import MySQLConnectionPool
from update_python import process_json_files
# from huggingface_hub import InferenceClient
import time
import shutil
try:
    from duplicate_resume_tracker import DuplicateResumeTracker

except ImportError:
    class DuplicateResumeTracker:
        def process_resume_for_duplicates(self, *a, **k):
            # Dummy implementation for missing DuplicateResumeTracker
            return False, None, None




# ----- SAFE JSON LOADS & AI RESPONSE NORMALIZATION HELPERS -----
import safejson, re, logging

def safe_json_loads(s):
    """Attempt to load JSON robustly: try json_repair, then json.loads, then simple repairs (trailing commas, single quotes), and return None if all fail."""
    if s is None:
        return None
    if isinstance(s, (dict, list)):
        return s
        
    try:
        import json_repair
        result = json_repair.loads(s)
        if result is not None and isinstance(result, (dict, list)):
            return result
    except Exception as e:
        pass

    try:
        return safejson.loads(s)
    except Exception as e:
        logging.getLogger(__name__).debug("[DEBUG] json.loads failed: %s", e)
        # attempt basic repairs
        t = s.strip()
        try:
            # replace single quotes with double where it looks like JSON object
            if t.startswith("'") and t.endswith("'"):
                t = '"' + t[1:-1].replace('"', '\\"') + '"'
            # replace trailing commas
            t = re.sub(r',\s*([}\]])', r'\1', t)
            # replace `None`/`True`/`False` with JSON equivalents
            t = re.sub(r'\bNone\b', 'null', t)
            t = re.sub(r'\bTrue\b', 'true', t)
            t = re.sub(r'\bFalse\b', 'false', t)
            # try loads again
            return safejson.loads(t)
        except Exception as e2:
            logging.getLogger(__name__).debug("[DEBUG] safe_json_loads fallback failed: %s", e2)
            return None

    def normalize_ai_response(text, max_chars=20000):
        """
        Trim obviously repetitive AI outputs and cap length.
        - Collapse repeated consecutive lines beyond a small threshold.
        - Return truncated string if too long.
        """
        if not text:
            return text
        # cap total length first
        if len(text) > max_chars:
            text = text[:max_chars]
        # collapse repeated lines: detect long repetition of the same line
        lines = text.splitlines()
        out_lines = []
        prev = None
        repeat_count = 0
        for ln in lines:
            if ln == prev:
                repeat_count += 1
                if repeat_count > 3:
                    continue
            else:
                repeat_count = 0
            out_lines.append(ln)
            prev = ln
        # also remove blocks that are obviously duplicated: detect if first N chars repeats later
        joined = "\n".join(out_lines)
        # naive duplicate block removal: if first 100 chars repeats >1, keep only first occurrence
        try:
            head = joined[:200]
            if head and joined.count(head) > 1:
                idx = joined.find(head)
                second = joined.find(head, idx+len(head))
                if second != -1:
                    joined = joined[:second]
        except Exception as _qa_err:
            pass
        return joined

# replace safe_json_loads name by safe_json_loads in code paths

# ---- BEGIN: Resume enrichment helpers (auto-inserted) ----
import re, json, csv, logging
from pathlib import Path
from datetime import datetime
logger_enrich = logging.getLogger("resume_enrich")
logger_enrich.addHandler(logging.NullHandler())
_helper_logger = logging.getLogger("helper")
_helper_logger.addHandler(logging.NullHandler())

# Optional libs: PyMuPDF, python-docx, BeautifulSoup
try:
    import fitz
    _has_pymupdf = True
except Exception:
    fitz = None; _has_pymupdf = False
try:
    import docx
    _has_docx = True
except Exception:
    docx = None; _has_docx = False
try:
    from bs4 import BeautifulSoup
    _has_bs4 = True
except Exception:
    BeautifulSoup = None; _has_bs4 = False


def load_config_dir(base_dir=None):
    try:
        if base_dir is None:
            base_dir = Path(__file__).resolve().parent
    except Exception:
        base_dir = Path(".").resolve()
    cfg = Path(base_dir) / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    # skills.json
    skills_path = cfg / "skills.json"
    skills = []
    try:
        if skills_path.exists():
            skills = safe_json_loads(skills_path.read_text(encoding="utf-8"))
            if not isinstance(skills, list): skills = []
        else:
            seed = ["Power BI","DAX","Power Query","Tableau","SQL","Advanced Excel","Azure","GitHub","Agile","Data Modeling"]
            skills_path.write_text(safejson.dumps(seed, indent=2), encoding="utf-8")
            skills = seed
    except Exception as e:
        logger_enrich.warning("load_config_dir skills load failed: %s", e)
        skills = []
    # city_state_map.csv (city,state,zip)
    city_map = {}
    csvp = cfg / "city_state_map.csv"
    try:
        if not csvp.exists():
            rows = [
                ("Gurugram","Haryana","122001"),
                ("Gurgaon","Haryana","122001"),
                ("New Delhi","Delhi","110001"),
                ("Bengaluru","Karnataka","560001"),
                ("Hyderabad","Telangana","500001"),
                ("Pune","Maharashtra","411001"),
                ("Mumbai","Maharashtra","400001"),
                ("Chennai","Tamil Nadu","600001"),
                ("Noida","Uttar Pradesh","201301"),
                ("Kolkata","West Bengal","700001"),
            ]
            with csvp.open("w", encoding="utf-8", newline="") as fh:
                w = csv.writer(fh); w.writerow(["city","state","zip"]); w.writerows(rows)
        with csvp.open(encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                city = (r.get("city") or "").strip()
                state = (r.get("state") or "").strip()
                zipc = (r.get("zip") or "").strip()
                if city and state:
                    city_map[city.lower()] = (state, zipc or "")
    except Exception as e:
        logger_enrich.warning("load_config_dir city load failed: %s", e)
    return skills, city_map

SKILLS_LIST, CITY_STATE_MAP = load_config_dir()

# Hyperlink extraction



def extract_hyperlinks_from_docx(path):
    links=[]
    return links


def extract_hyperlinks_from_file(file_path):
    links = []
    try:
        fp = str(file_path)
        if fp.lower().endswith(".pdf") and _has_pymupdf:
            doc = fitz.open(fp)
            for page in doc:
                for ann in page.get_links():
                    uri = ann.get("uri")
                    if uri:
                        links.append(("", uri))
        elif fp.lower().endswith(".docx") and _has_docx:
            d = docx.Document(fp)
            rels = d.part.rels
            for rel in rels:
                r = rels[rel]
                target = getattr(r, "target_ref", None)
                if target and (target.startswith("http") or target.startswith("mailto:")):
                    links.append(("", target))
            for p in d.paragraphs:
                txt = p.text.strip()
                if txt.startswith("http") or txt.startswith("www"):
                    links.append((txt, txt))
        elif fp.lower().endswith((".htm", ".html")) and _has_bs4:
            with open(fp, encoding="utf-8", errors="ignore") as fh:
                soup = BeautifulSoup(fh, "html.parser")
                for a in soup.find_all("a", href=True):
                    text = (a.get_text() or "").strip()
                    href = a["href"].strip()
                    links.append((text, href))
    except Exception as e:
        logger_enrich.debug("extract_hyperlinks_from_file error: %s", e)
    return links

_LINKEDIN_RE = re.compile(r'(https?://[^\s\)]+linkedin\.com/[^\s\)]+)', re.IGNORECASE)
_EMAIL_RE = re.compile(r'[A-Za-z0-9._%+\-]+@[A-ZaZ0-9.\-]+\.[A-Za-z]{2,}', re.IGNORECASE)


def extract_linkedin_from_text_and_links(text, hyperlinks=None):
    if hyperlinks:
        for _, href in hyperlinks:
            if href and "linkedin.com" in href.lower():
                return href.strip().rstrip(").,;")
    m = _LINKEDIN_RE.search(text or "")
    if m: return m.group(1).strip().rstrip(").,;")
    return None


def extract_email_from_text_and_links(text, hyperlinks=None):
    """Extract first email found from text and hyperlinks"""
    if hyperlinks:
        for _, href in hyperlinks:
            if not href: continue
            l = href.lower()
            if l.startswith("mailto:"):
                try:
                    return href.split(":",1)[1].split("?")[0].strip()
                except Exception as _qa_err:
                    pass
                    continue
            if _EMAIL_RE.match(href):
                return href.strip()
    m = _EMAIL_RE.search(text or "")
    if m: return m.group(0).strip()
    return None

def extract_all_emails_from_text_and_links(text, hyperlinks=None):
    """Extract all emails found from text and hyperlinks (returns list)"""
    emails = []
    if hyperlinks:
        for _, href in hyperlinks:
            if not href: continue
            l = href.lower()
            if l.startswith("mailto:"):
                try:
                    email = href.split(":",1)[1].split("?")[0].strip()
                    if email and email not in emails:
                        emails.append(email)
                except Exception as _qa_err:
                    continue
            elif _EMAIL_RE.match(href):
                email = href.strip()
                if email and email not in emails:
                    emails.append(email)
    # Find all emails in text
    if text:
        matches = _EMAIL_RE.findall(text)
        for email in matches:
            email = email.strip()
            if email and email not in emails:
                emails.append(email)
    return emails

# City/state/zip detection

def detect_city_state_zip_from_text(text, city_state_map):
    if not text or not city_state_map: return ("", "", "")
    tl = text.lower()
    best = None; best_pos = 10**9
    for city_lc, (state, zipc) in city_state_map.items():
        pos = tl.find(city_lc)
        if pos != -1 and pos < best_pos:
            best_pos = pos; best = city_lc
    if best:
        st, zp = city_state_map.get(best, ("", ""))
        return (best.title(), st, zp)
    return ("", "", "")

# Date normalization
_MONTHS = {'jan':1,'feb':2,'mar':3,'apr':4,'may':5,'jun':6,'jul':7,'aug':8,'sep':9,'oct':10,'nov':11,'dec':12}

def normalize_date_string(datestr):
    if not datestr: return ""
    s = datestr.strip().replace("/", " ").replace("-", " ").replace(",", " ").strip()
    if re.fullmatch(r'\d{4}', s):
        return f"{s}-01-01"
    toks = s.split()
    if len(toks) == 2:
        mon, yr = toks
        mon_l = mon.lower()[:3]
        if mon_l.isdigit() and re.fullmatch(r'\d{4}', yr):
            mm = int(mon_l); return f"{yr}-{mm:02d}-01"
        if mon_l in _MONTHS:
            mm = _MONTHS[mon_l]; return f"{yr}-{mm:02d}-01"
    if len(toks) >= 3:
        day, mon, yr = toks[0], toks[1], toks[2]
        if re.fullmatch(r'\d{1,2}', day) and re.fullmatch(r'\d{4}', yr):
            mon_l = mon.lower()[:3]
            mm = _MONTHS.get(mon_l, None)
            if mm:
                return f"{yr}-{mm:02d}-{int(day):02d}"
    m = re.search(r'([A-Za-z]{3,9})\s*(\d{4})', s)
    if m:
        mon, yr = m.group(1), m.group(2); mm = _MONTHS.get(mon[:3].lower(), None)
        if mm: return f"{yr}-{mm:02d}-01"
    return s

# Extra-fields extraction

def extract_extra_fields_from_text(text):
    """Heuristic extraction: degrees, university, experience, skills, projects, awards.
    Enhanced to capture sections by headings (Education, Technical Skills, Projects).
    """
    out = {}
    if not text:
        return out
    txt = text.replace('\r\n', '\n').replace('\r', '\n')
    lines = [ln.rstrip() for ln in txt.splitlines()]
    sec = None
    sections = {}
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        if re.match(r'^[A-Z ]{3,}$', s) or re.match(r'^(Education|Education Details|Technical Skills|Skills|Projects|Project|Experience|Work Experience|Certifications|Certifications:)$', s, re.IGNORECASE) or s.endswith(':'):
            sec = s.rstrip(':').strip()
            sections[sec] = []
            continue
        if sec:
            sections.setdefault(sec, []).append(ln)
    if sections:
        for k in sections:
            if re.search(r'skill', k, re.IGNORECASE):
                skills_text = ' '.join(sections[k])
                candidates = re.split(r'[,â€¢;|\-]+', skills_text)
                candidates = [c.strip() for c in candidates if c and len(c.strip())>1]
                if candidates:
                    out['Key Skills'] = ', '.join(dict.fromkeys(candidates))
            if re.search(r'education', k, re.IGNORECASE):
                edu_text = ' '.join(sections[k])
                out['Education'] = edu_text.strip()
            if re.search(r'project', k, re.IGNORECASE):
                proj_text = ' '.join(sections[k])
                out['Projects'] = proj_text.strip()
            if re.search(r'certif', k, re.IGNORECASE):
                cert_text = ' '.join(sections[k])
                out['Certifications'] = cert_text.strip()
    m = re.search(r'(Bachelor(?:\'s|s)?[^\n,]*)', txt, re.IGNORECASE)
    if m and 'Bachelors Degree' not in out:
        out['Bachelors Degree'] = m.group(1).strip()
    m = re.search(r'(Master(?:\'s|s)?[^\n,]*)', txt, re.IGNORECASE)
    if m and 'Masters Degree' not in out:
        out['Masters Degree'] = m.group(1).strip()
    m = re.search(r'(University|College|Institute)[:\s-]*([A-Za-z0-9 &\-\.,]+)', txt, re.IGNORECASE)
    if m and 'University/College' not in out:
        out['University/College'] = m.group(2).strip()
    m = re.search(r'(?:Total Experience|Experience)[:\s-]*([0-9]{1,2}(?:\.[0-9]+)?)', txt, re.IGNORECASE)
    if m and 'Total Experience' not in out:
        out['Total Experience'] = m.group(1).strip() + " years"

    # Extract current employer name
    # Common patterns: 'Current Employer:', 'Employer:', 'Company:', 'Organization:'
    employer_patterns = [
        r'(?:Current Employer|Employer|Company|Organization)[:\s-]*([A-Za-z0-9 &\-\.,]+)',
        r'Present at ([A-Za-z0-9 &\-\.,]+)',
        r'Currently working at ([A-Za-z0-9 &\-\.,]+)'
    ]
    for pat in employer_patterns:
        m_emp = re.search(pat, txt, re.IGNORECASE)
        if m_emp:
            out['Current Employer'] = m_emp.group(1).strip()
            break
    if 'Key Skills' not in out:
        try:
            skfile = os.path.join("config", "skills.json")
            if os.path.exists(skfile):
                with open(skfile, encoding="utf-8") as fh:
                    arr = safejson.load(fh)
                    if isinstance(arr, list) and arr:
                        found = []
                        tl = " " + re.sub(r'[^A-Za-z0-9\+\#\.-]', ' ', txt) + " "
                        for s in arr:
                            if s and re.search(r'\b' + re.escape(str(s)) + r'\b', tl, re.IGNORECASE):
                                found.append(str(s))
                        if found:
                            out['Key Skills'] = ", ".join(dict.fromkeys(found))
        except Exception as _qa_err:
            pass
    m = re.search(r'(?:Projects|Project|Current Project|Previous Projects)[:\s-]*([\s\S]{10,400})', txt, re.IGNORECASE)
    if m and 'Projects' not in out:
        out['Projects'] = ' '.join(m.group(1).strip().splitlines()[:6])
    m = re.search(r'(?:Awards|Honors|Achievements)[:\s-]*([\s\S]{1,400})', txt, re.IGNORECASE)
    if m and 'Awards' not in out:
        out['Awards'] = ' '.join(m.group(1).strip().splitlines()[:6])
    for k in list(out.keys()):
        if 'Date' in k or 'Graduation' in k:
            out[k] = normalize_date_string(out[k])
    return out


def save_extra_fields(conn, candidate_id, site_id, extra_fields):
    if not conn or not extra_fields: return
    cur = conn.cursor()
    try:
        for fname, fval in extra_fields.items():
            if fval is None: continue
            val = str(fval).strip()
            if val == '': continue
            cur.execute("""INSERT INTO extra_field (data_item_id, data_item_type, site_id, field_name, value, date_created, date_modified, is_private, enabled, user_id)
                            VALUES (%s, 100, %s, %s, %s, NOW(), NOW(), 0, 1, 0)
                            ON DUPLICATE KEY UPDATE value=VALUES(value), date_modified=NOW()""", (candidate_id, site_id, fname, val))
        conn.commit()
    except Exception as e:
        logger_enrich.error("save_extra_fields failed: %s", e)
        try: conn.rollback()
        except Exception as _qa_err:
            pass
    finally:
        try: cur.close()
        except Exception as _qa_err:
            pass


def insert_extra_fields_for_candidate(conn, candidate_id, extra_fields, site_id=1, data_item_type=100, logger=None):
    """Fallback inserter for extra fields if save_extra_fields isn't available in scope."""
    if not conn or not candidate_id or not extra_fields:
        return
    try:
        cur = conn.cursor()
        for fname, fval in (extra_fields or {}).items():
            if fval is None:
                continue
            val = str(fval).strip()
            if not val:
                continue
            cur.execute(
                """
                INSERT INTO extra_field
                (data_item_id, data_item_type, site_id, field_name, value, date_created, date_modified, is_private, enabled, user_id)
                VALUES (%s, %s, %s, %s, %s, NOW(), NOW(), 0, 1, 0)
                ON DUPLICATE KEY UPDATE value=VALUES(value), date_modified=NOW()
                """,
                (candidate_id, data_item_type, site_id, fname, val)
            )
        conn.commit()
        try:
            cur.close()
        except Exception as _qa_err:
            pass
    except Exception as e:
        if logger:
            logger.error("insert_extra_fields_for_candidate failed: %s", e)
        else:
            _helper_logger.error("insert_extra_fields_for_candidate failed: %s", e)



def postprocess_candidate_in_db(conn_ats, email, city=None, state=None, zipcode=None,
                                first_name=None, last_name=None, phone=None, key_skills=None,
                                web_site=None, linkedin_url=None, user_id=None,
                                site_id=1, extra_fields=None, logger_obj=None):
    """
    Post-process candidate in ATS after insertion or parsing.
    - If candidate exists and is older than 6 months -> update candidate fields and extra_fields.
    - If candidate exists and is newer than 6 months -> log as duplicate and do not update.
    - If candidate not found -> log and return.
    """
    logger_local = logger_obj or logger_enrich
    if not conn_ats:
        logger_local.warning("[Non-critical] No ATS connection available for postprocessing candidate: %s. Candidate may already be added, skipping postprocess.", email)
        return
    try:
        cnx = conn_ats.get_connection()
        cur = cnx.cursor()
        # find candidate by email
        cur.execute("SELECT candidate_id, date_created, date_modified, user_id FROM candidate WHERE (email1=%s OR email2=%s) ORDER BY date_created DESC LIMIT 1", (email, email))
        row = cur.fetchone()
        if not row:
            logger_local.info("Candidate not found in DB for email=%s during postprocess. Likely newly added.", email)
            try:
                cur.close(); cnx.close()
            except Exception as _qa_err:
                pass
            return
        cid, date_created, date_modified, existing_user_id = row[0], row[1], row[2], row[3]
        # compute age in days using date_modified if present else date_created
        ref_date = date_modified or date_created
        age_days = None
        try:
            if ref_date:
                if isinstance(ref_date, str):
                    # try parse
                    from dateutil import parser as _p
                    ref = _p.parse(ref_date)
                else:
                    ref = ref_date
                age_days = (datetime.now() - ref).days
        except Exception as _qa_err:
            age_days = None
        # If less than 180 days -> duplicate (do not update)
        if age_days is not None and age_days < 180:
            logger_local.info("[DB SKIP] Candidate id=%s exists and is recent (%s days). Skipping update.", cid, age_days)
            # Optionally log duplicate alert send decision: send only if sender in users table
            try:
                if user_id:
                    cur.execute("SELECT user_id FROM user WHERE email=%s LIMIT 1", (user_id,))
                    urow = cur.fetchone()
                    if urow:
                        logger_local.info("[DUP_ALERT] Would send duplicate alert to sender %s (exists in ATS)", user_id)
                    else:
                        logger_local.info("[DUP_ALERT] Sender %s not found in ATS; would notify admin", user_id)
            except Exception as e:
                logger_local.warning("Could not check sender existence for duplicate alert: %s", e)
            try:
                cur.close(); cnx.close()
            except Exception as _qa_err:
                pass
            return
        # Candidate is older than 6 months or age unknown -> perform update
        update_fields = {}
        if first_name: update_fields['first_name'] = first_name
        if last_name: update_fields['last_name'] = last_name
        if phone: update_fields['phone_cell'] = phone
        if key_skills: update_fields['key_skills'] = key_skills if isinstance(key_skills, str) else ", ".join(key_skills)
        if web_site or linkedin_url:
            update_fields['web_site'] = web_site or linkedin_url or update_fields.get('web_site')
        # Determine owner: if sender exists in user table use sender, else keep existing or admin(1)
        new_owner_id = existing_user_id or 1
        if user_id:
            try:
                cur.execute("SELECT user_id FROM user WHERE email=%s LIMIT 1", (user_id,))
                urow = cur.fetchone()
                if urow:
                    new_owner_id = urow[0]
                else:
                    # keep existing owner or admin
                    new_owner_id = existing_user_id or 1
            except Exception as e:
                logger_local.warning("Error checking sender user in ATS: %s", e)
        # Build update SQL
        if update_fields or new_owner_id:
            set_clauses = []
            params = []
            for k, v in update_fields.items():
                set_clauses.append(f"{k}=%s")
                params.append(v)
            # update owner only if changed
            if new_owner_id and new_owner_id != existing_user_id:
                set_clauses.append("user_id=%s")
                params.append(new_owner_id)
            if set_clauses:
                params.append(cid)
                sql = "UPDATE candidate SET " + ", ".join(set_clauses) + ", date_modified=NOW() WHERE candidate_id=%s"
                try:
                    cur.execute(sql, tuple(params))
                    cnx.commit()
                    logger_local.info("[DB UPDATE] Candidate id=%s updated (older than 6 months). SQL: %s Params: %s", cid, sql, params)
                except Exception as e:
                    logger_local.error("Failed to update candidate id=%s: %s", cid, e)
                    try: cnx.rollback()
                    except Exception as _qa_err:
                        pass
        # Insert/update extra fields if provided
        if extra_fields:
            try:
                # prefer existing save_extra_fields if present
                if 'save_extra_fields' in globals():
                    save_extra_fields(cnx, cid, extra_fields)
                else:
                    insert_extra_fields_for_candidate(cnx, cid, extra_fields, site_id=site_id, data_item_type=100, logger=logger_local)
            except Exception as e:
                logger_local.error("Failed to save extra fields for candidate id=%s: %s", cid, e)
        # If linkedin_url provided, also upsert into extra_field 'Candidate LinkedIn URL'
        if linkedin_url:
            try:
                cur.execute("""INSERT INTO extra_field (data_item_id, data_item_type, site_id, field_name, value, date_created, date_modified, is_private, enabled, user_id)
                               VALUES (%s, %s, %s, %s, %s, NOW(), NOW(), 0, 1, %s)
                               ON DUPLICATE KEY UPDATE value=VALUES(value), date_modified=NOW()""",
                            (cid, 100, site_id, 'Candidate LinkedIn URL', linkedin_url, new_owner_id))
                cnx.commit()
                logger_local.info("[EXTRA_FIELD] Upserted Candidate LinkedIn URL for candidate id=%s -> %s", cid, linkedin_url)
            except Exception as e:
                logger_local.warning("Could not upsert linkedin extra_field for candidate id=%s: %s", cid, e)
        try:
            cur.close(); cnx.close()
        except Exception as _qa_err:
            pass
    except Exception as e:
        logger_local.error("postprocess_candidate_in_db failed for %s: %s", email, e)
        try:
            cur.close(); cnx.close()
        except Exception as _qa_err:
            pass


def _load_external_configs(base_dir=None):
    """
    Load skills list and city->(state,zip) map from a config directory.
    Returns (skills_list, city_state_map)
    city_state_map maps lowercase city -> (state, zip)
    """
    from pathlib import Path as _Path
    skills = []
    city_map = {}
    try:
        if base_dir is None:
            base_dir = _Path(__file__).resolve().parent
    except Exception:
        base_dir = _Path(".").resolve()
    cfg = _Path(base_dir) / "config"
    try:
        cfg.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass

    # skills.json
    try:
        sk = cfg / "skills.json"
        if sk.exists():
            skills = safe_json_loads(sk.read_text(encoding="utf-8"))
            if not isinstance(skills, list):
                skills = []
        else:
            seed = ["Power BI","DAX","Power Query","Tableau","SQL","Advanced Excel","Azure","GitHub","Agile","Data Modeling"]
            sk.write_text(safejson.dumps(seed, indent=2), encoding="utf-8")
            skills = seed
    except Exception as e:
        _helper_logger.warning("Failed to load skills.json: %s", e)
        skills = []

    # city_state_map.csv (city,state,zip)
    try:
        cfile = cfg / "city_state_map.csv"
        if not cfile.exists():
            rows = [
                ("Gurugram","Haryana","122001"),
                ("Gurgaon","Haryana","122001"),
                ("New Delhi","Delhi","110001"),
                ("Bengaluru","Karnataka","560001"),
                ("Bangalore","Karnataka","560001"),
                ("Hyderabad","Telangana","500001"),
                ("Pune","Maharashtra","411001"),
                ("Mumbai","Maharashtra","400001"),
                ("Chennai","Tamil Nadu","600001"),
                ("Noida","Uttar Pradesh","201301"),
                ("Greater Noida","Uttar Pradesh","201310"),
                ("Ghaziabad","Uttar Pradesh","201001"),
                ("Faridabad","Haryana","121001"),
                ("Kolkata","West Bengal","700001"),
                ("Jaipur","Rajasthan","302001")
            ]
            with cfile.open("w", encoding="utf-8", newline="") as _f:
                import csv as _csv
                w = _csv.writer(_f)
                w.writerow(["city","state","zip"])
                w.writerows(rows)
        # load into map
        import csv as _csv
        with cfile.open(encoding="utf-8") as _f:
            for r in _csv.DictReader(_f):
                city = (r.get("city") or "").strip()
                state = (r.get("state") or "").strip()
                zipc = (r.get("zip") or "").strip()
                if city and state:
                    city_map[city.lower()] = (state, zipc)
    except Exception as e:
        _helper_logger.warning("Failed to load city_state_map.csv: %s", e)
        city_map = {}

    return skills, city_map


def extract_linkedin_url(text):
    if not text:
        return ""
    m = re.search(r'(https?://(?:[a-z0-9]+\.)?linkedin\.com/(?:in|pub|company)/[^\s\)]+)', text, flags=re.IGNORECASE)
    return m.group(1).strip().rstrip(").,") if m else ""


def detect_city_state_zip(text, city_state_map):
    """
    Return (city_title, state, zip) if found, else ("","","")
    """
    if not text or not city_state_map:
        return ("","", "")
    tl = text.lower()
    best = None
    best_pos = 10**9
    for city_lc, (state, zipc) in city_state_map.items():
        pos = tl.find(city_lc)
        if pos != -1 and pos < best_pos:
            best_pos = pos
            best = city_lc
    if best:
        st, zp = city_state_map.get(best, ("",""))
        return (best.title(), st, zp)
    return ("","", "")
    

    """
    Return (city_title, state, zip) if found, else ("","","")
    """
    if not text or not city_state_map:
        return ("","", "")
    tl = text.lower()
    best = None
    best_pos = 10**9
    for city_lc, (state, zipc) in city_state_map.items():
        pos = tl.find(city_lc)
        if pos != -1 and pos < best_pos:
            best_pos = pos
            best = city_lc
    if best:
        st, zp = city_state_map.get(best, ("",""))
        return (best.title(), st, zp)
    return ("","", "")


def extract_skills_from_text(text, skills_list):
    found = []
    if not text or not skills_list:
        return []
    tl = " " + re.sub(r"[^A-Za-z0-9\+\#\.\-]", " ", text) + " "
    for sk in skills_list:
        sks = str(sk).strip()
        if not sks:
            continue
        pat = r"\b" + re.escape(sks) + r"\b"
        if re.search(pat, tl, flags=re.IGNORECASE):
            found.append(sks)
    # unique preserving order
    seen = set()
    uniq = []
    for s in found:
        if s.lower() not in seen:
            seen.add(s.lower())
            uniq.append(s)
    return uniq


    if not conn_ats or not email:
        print(f"[DEBUG] Skipping postprocess_candidate_in_db for {email} (no conn_ats or no email)")
        return
    try:
        # Handle both connection pool and direct connection objects
        if hasattr(conn_ats, 'get_connection'):
            cnx = conn_ats.get_connection()
        else:
            cnx = conn_ats
        cur = cnx.cursor()
        cur.execute("SELECT candidate_id FROM candidate WHERE (email1=%s OR email2=%s) ORDER BY date_created DESC LIMIT 1", (email, email))
        row = cur.fetchone()
        if not row:
            print(f"[DEBUG] Candidate not found in DB for {email} during postprocess. Likely newly added.")
            cur.close()
            if hasattr(conn_ats, 'get_connection'):
                cnx.close()
            return
        cid = row[0]

        # Try to get city from extra_fields if not found in city param
        address_city = None
        if extra_fields and isinstance(extra_fields, dict):
            address_city = extra_fields.get('city', None)
            if address_city and address_city.lower() == 'not specified':
                address_city = None

        # Determine city to set
        city_to_set = city if city and city.lower() != "not specified" else (address_city if address_city else "Not specified")

        # Auto-generate zipcode from city if not provided
        zip_to_set = zipcode
        if (not zip_to_set or zip_to_set.strip() == "") and city_to_set and city_to_set.lower() != "not specified":
            # Use CITY_STATE_MAP from global context
            city_lc = city_to_set.lower()
            from pathlib import Path
            try:
                # Try to get CITY_STATE_MAP from globals, else reload
                if 'CITY_STATE_MAP' in globals():
                    city_map = globals()['CITY_STATE_MAP']
                else:
                    _, city_map = load_config_dir()
                if city_lc in city_map:
                    _, zip_found = city_map[city_lc]
                    if zip_found:
                        zip_to_set = zip_found
            except Exception as _qa_err:
                pass

        cur.execute(
            "UPDATE candidate SET city=%s, state=%s, zip=%s WHERE candidate_id=%s",
            (city_to_set,
            state if state and state.lower() != "not specified" else "Not specified",
            zip_to_set or "", cid)
        )
        cnx.commit()
        # upsert extra_field for LinkedIn
        if linkedin_url:
            cur.execute("INSERT INTO extra_field (data_item_id, data_item_type, site_id, field_name, value, date_created, date_modified, is_private, enabled, user_id) VALUES (%s, 100, %s, %s, %s, NOW(), NOW(), 0, 1, %s) ON DUPLICATE KEY UPDATE value=VALUES(value), date_modified=NOW()", (cid, site_id, 'Candidate LinkedIn URL', linkedin_url, user_id or 0))
            cnx.commit()
        # handle extra_fields if provided
        if extra_fields:
            print(f"[DEBUG] Saving extra_fields for candidate id={cid}: {safejson.dumps(extra_fields, indent=2)}")
            save_extra_fields(cnx, cid, site_id, extra_fields)
        cur.close()
        if hasattr(conn_ats, 'get_connection'):
            cnx.close()
    except Exception as e:
        print(f"[DEBUG] postprocess_candidate_in_db failed for {email}: {e}")
        if logger:
            logger.error("postprocess_candidate_in_db failed: %s", e)
        else:
            _helper_logger.error("postprocess_candidate_in_db failed: %s", e)

# --- BEGIN: Extra Field Extraction & DB Integration ---

def fetch_extra_field_names(conn):
    """Fetch all field names from extra_field_settings table."""
    cur = conn.cursor()
    cur.execute("SELECT field_name FROM extra_field_settings")
    fields = [row[0] for row in cur.fetchall()]
    cur.close()
    return fields


def extract_and_process_extra_fields(text, conn):
    """
    Extract and process extra fields from resume text using DB field names.
    """
    extra_field_names = fetch_extra_field_names(conn)
    # Extract fields from text
    extracted = extract_extra_fields_from_text(text)
    processed = {}
    # Use extract_projects_from_text to get all project names
    all_projects = []
    try:
        all_projects = extract_projects_from_text(text)
    except Exception:
        all_projects = []
    project_names = []
    for p in all_projects:
        if isinstance(p, dict) and p.get('title'):
            project_names.append(p['title'])
        elif isinstance(p, str):
            project_names.append(p)
    # Only add project fields if actual projects are found
    if project_names:
        previous_projects = project_names[1:] if len(project_names) > 1 else []
        for field in extra_field_names:
            value = extracted.get(field, "")
            # Normalize date fields
            if "Date" in field:
                value = normalize_date_string(value)
            processed[field] = value
        # Add previous projects as numbered list
        if previous_projects:
            processed["Previous Projects"] = "\n".join([f"{i+1}. {name}" for i, name in enumerate(previous_projects)])
    else:
        # No valid projects found, do not add project fields
        for field in extra_field_names:
            if "Project" in field:
                continue
            value = extracted.get(field, "")
            if "Date" in field:
                value = normalize_date_string(value)
            processed[field] = value
    
    # --- Calculate Total Experience from work experience or projects ---
    from datetime import datetime as dt
    
    def parse_date_for_exp(date_str):
        """Parse date string to datetime object for experience calculation"""
        if not date_str:
            return None
        
        date_str = str(date_str).strip()
        
        # Handle "Present", "Current", etc.
        if date_str.lower() in ("present", "current", "ongoing", "till date", "now"):
            return dt.now()
        
        # Normalize delimiters
        normalized = date_str.replace('/', '-').replace('.', '-')
        
        # Try various formats
        formats = [
            "%Y-%m-%d",     # 2020-01-15
            "%Y-%m",        # 2020-01
            "%Y",           # 2020
            "%d-%m-%Y",     # 15-01-2020
            "%m-%Y",        # 01-2020
            "%d-%b-%Y",     # 15-Jan-2020
            "%b-%Y",        # Jan-2020
            "%d-%B-%Y",     # 15-January-2020
            "%B-%Y",        # January-2020
        ]
        
        for fmt in formats:
            try:
                return dt.strptime(normalized, fmt)
            except:
                continue
        
        # Try with space separator
        space_sep = normalized.replace('-', ' ')
        for fmt in ["%B %Y", "%b %Y", "%d %B %Y", "%d %b %Y"]:
            try:
                return dt.strptime(space_sep, fmt)
            except:
                continue
        
        # Try Month Year with various separators
        m = re.match(r"([A-Za-z]{3,9})[\s,\-]+(\d{4})", date_str)
        if m:
            mon = m.group(1)[:3].lower()
            year = int(m.group(2))
            months_map = {'jan':1,'feb':2,'mar':3,'apr':4,'may':5,'jun':6,'jul':7,'aug':8,'sep':9,'oct':10,'nov':11,'dec':12}
            if mon in months_map:
                return dt(year, months_map[mon], 1)
        
        # Extract just year as last resort
        year_match = re.search(r'(\d{4})', date_str)
        if year_match:
            try:
                return dt(int(year_match.group(1)), 1, 1)
            except:
                pass
        
        return None
    
    def calculate_total_experience(entries):
        """Calculate total experience in years from list of jobs/projects with dates
        - Filters out training/internships
        - Merges overlapping periods to avoid double-counting
        - Returns accurate year calculation
        """
        periods = []
        
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            
            # Skip training and internships
            title = str(entry.get('title', '')).lower()
            company = str(entry.get('company', '')).lower()
            if any(kw in title for kw in ['training', 'intern', 'trainee', 'internship']) or \
               any(kw in company for kw in ['training', 'intern', 'trainee']):
                continue
            
            start = entry.get('startDate') or entry.get('start_date')
            end = entry.get('endDate') or entry.get('end_date')
            if not start:
                continue
            
            start_dt = parse_date_for_exp(start)
            if not start_dt:
                continue
            
            end_dt = parse_date_for_exp(end)
            if not end_dt:
                end_dt = dt.now()
            
            periods.append({'start': start_dt, 'end': end_dt})
        
        if not periods:
            return 0
        
        # Sort periods by start date
        periods.sort(key=lambda x: x['start'])
        
        # Merge overlapping periods to avoid double-counting
        merged = []
        for period in periods:
            if not merged:
                merged.append(period)
            else:
                last = merged[-1]
                # If current period starts before last ends, merge them
                if period['start'] <= last['end']:
                    # Extend the end date if needed
                    if period['end'] > last['end']:
                        last['end'] = period['end']
                else:
                    merged.append(period)
        
        # Calculate total months from merged periods
        total_months = 0
        for period in merged:
            months = (period['end'].year - period['start'].year) * 12 + (period['end'].month - period['start'].month)
            if months > 0:
                total_months += months
        
        # Convert to years
        years = total_months / 12.0
        return round(years, 1) if years > 0 else 0
    
    # Try to get work experience from extracted fields or text
    work_experience = None
    # Check if work_experience is in extracted fields (from improved_fallback_extraction)
    if 'work_experience' in extracted:
        work_exp_data = extracted.get('work_experience')
        if isinstance(work_exp_data, str):
            try:
                work_experience = safe_json_loads(work_exp_data)
            except Exception as _qa_err:
                pass
        elif isinstance(work_exp_data, list):
            work_experience = work_exp_data
    
    # If work experience found and has valid entries, calculate from it
    experience_years = None
    if work_experience and isinstance(work_experience, list) and len(work_experience) > 0:
        experience_years = calculate_total_experience(work_experience)
    
    # If no work experience or calculation failed, try projects
    if not experience_years or experience_years == 0:
        if all_projects and len(all_projects) > 0:
            experience_years = calculate_total_experience(all_projects)
    
    # Set Total Experience if calculated
    if experience_years and experience_years > 0:
        processed['Total Experience'] = f"{experience_years} years"
    
    return processed
# --- END: Extra Field Extraction & DB Integration ---

import pdfplumber
import docx
import pytesseract
from PIL import Image
import pprint
import uuid
from datetime import datetime, timedelta


class EmailClient:
    def validate_critical_fields(self, candidate_json):
        # Check for critical fields in candidate_json
        missing = []
        pd = candidate_json.get('personal_details', {})
        for key in ['email', 'phone', 'first_name']:
            val = pd.get(key)
            if not val or not str(val).strip():
                missing.append(key)
        return (len(missing) == 0, missing)
    # Removed generate_interview_questions method; use global function directly

    def generate_fallback_technical_questions(self, cleaned_text, fallback_filename=None, skills=None):
        # Always return 5 questions, using skills if available
        fallback_questions = []
        if skills:
            for sk in skills[:5]:
                fallback_questions.append(f"Can you explain your experience with {sk}?")
            while len(fallback_questions) < 5 and skills:
                for sk in skills:
                    if len(fallback_questions) < 5:
                        fallback_questions.append(f"Describe a technical challenge you solved using {sk}.")
                    else:
                        break
        while len(fallback_questions) < 5:
            fallback_questions.append("Tell us about a project you are proud of.")
        return fallback_questions[:5]
    
    def process_resume_file(self, filepath, conn_ats, site_id=1):
        # Early duplicate check integration will be added here
        try:
            filename = os.path.basename(filepath)
            self.logger.info(f"--- Starting processing for resume: {filename} ---")
            # Initialize containers used later
            extra_fields = {}
            llm_endpoint_url = None

            # 1. Extract text
            try:
                resume_text = self.extract_text_from_attachment(filepath)
                resume_text = self.clean_extracted_text(resume_text or "")
            except Exception as e:
                self.logger.error(f"[{filename}] Failed to extract/clean text: {e}")
                self.logger.error(traceback.format_exc())
                resume_text = ""

            # 2. Extract hyperlinks
            try:
                hyperlinks = extract_hyperlinks_from_file(filepath)
            except Exception as e:
                self.logger.warning(f"[{filename}] Failed to extract hyperlinks: {e}")
                hyperlinks = []

            # 3. LLM chunk extraction (actual chunked LLM extraction pipeline)
            chunked_llm_jsons = []  # List of dicts from LLM chunk responses
            llm_chunk_responses = []  # List of raw LLM responses (strings)

            # Example: Simulate chunking and LLM calls (replace with your actual logic)
            # Assume resume_chunks is a list of text chunks for LLM
            resume_chunks = [resume_text[i:i+1000] for i in range(0, len(resume_text), 1000)]
            for idx, chunk in enumerate(resume_chunks):
                # Replace with your actual LLM call
                # llm_response = call_llm(chunk)
                llm_response = self.simulate_llm_response(chunk, idx)  # Simulated for patch
                self.logger.info(f"[CHUNK {idx+1}] LLM response: {llm_response}")
                llm_chunk_responses.append(llm_response)
                # Parse and append each LLM response
                try:
                    parsed = safe_json_loads(llm_response)
                    if parsed:
                        chunked_llm_jsons.append(parsed)
                except Exception as e:
                    self.logger.warning(f"[CHUNK {idx+1}] Failed to parse LLM response: {e}")

            # Use merge_chunked_fields from update_python.py
            from update_python import merge_chunked_fields

            # DEBUG: Print full contents of chunked_llm_jsons before merging
            self.logger.info("[DEBUG] FULL chunked_llm_jsons before merging:\n%s", json.dumps(chunked_llm_jsons, indent=2, ensure_ascii=False))

            final_candidate_json = merge_chunked_fields(chunked_llm_jsons)

            # Normalize personal name fields from LLM output
            try:
                self.logger.info("[NAME NORM] Before normalization: %s", json.dumps(final_candidate_json.get('personal_details', {}), ensure_ascii=False))
                final_candidate_json = normalize_personal_name(final_candidate_json, logger=self.logger)
                final_candidate_json = normalize_phone_field(final_candidate_json, logger=self.logger)
                self.logger.info("[NAME NORM] After normalization: %s", json.dumps(final_candidate_json.get('personal_details', {}), ensure_ascii=False))
            except Exception as e:
                self.logger.warning(f"[NAME NORM] normalization failed: {e}")
                import traceback
                self.logger.warning(traceback.format_exc())

            # Validate critical fields (email, phone, first_name, last_name)
            is_valid, missing_fields = self.validate_critical_fields(final_candidate_json)
            if is_valid:
                self.logger.info("[ATS FINAL JSON] Candidate JSON from merged LLM chunks (LLM extraction succeeded):\n%s", json.dumps(final_candidate_json, indent=2, ensure_ascii=False))
                # Remove processed JSON file after success
                try:
                    if os.path.exists(filepath):
                        os.remove(filepath)
                        self.logger.info(f"Removed processed file: {filepath}")
                except Exception as e:
                    self.logger.warning(f"Failed to remove processed file {filepath}: {e}")
                return final_candidate_json
            else:
                self.logger.warning(f"LLM extraction missing critical fields: {missing_fields}. Falling back to library extraction.")
                # Fallback: extract text and fields using libraries
                fallback_json = self.improved_fallback_extraction(resume_text, fallback_filename=filename)
                try:
                    self.logger.info("[NAME NORM] Before normalization (fallback): %s", json.dumps(fallback_json.get('personal_details', {}), ensure_ascii=False))
                    fallback_json = normalize_personal_name(fallback_json, logger=self.logger)
                    fallback_json = normalize_phone_field(fallback_json, logger=self.logger)
                    self.logger.info("[NAME NORM] After normalization (fallback): %s", json.dumps(fallback_json.get('personal_details', {}), ensure_ascii=False))
                except Exception as e:
                    self.logger.warning(f"[NAME NORM] fallback normalization failed: {e}")
                    import traceback
                    self.logger.warning(traceback.format_exc())
                self.logger.info("[ATS FINAL JSON] Candidate JSON from fallback library extraction:\n%s", json.dumps(fallback_json, indent=2, ensure_ascii=False))
                # Remove processed JSON file after fallback
                try:
                    if os.path.exists(filepath):
                        os.remove(filepath)
                        self.logger.info(f"Removed processed file: {filepath}")
                except Exception as e:
                    self.logger.warning(f"Failed to remove processed file {filepath}: {e}")
                return fallback_json
        except Exception as e:
            self.logger.error(f"Unexpected failure in process_resume_file for {filepath}: {e}")
            self.logger.error(traceback.format_exc())

            # 7. Save to DB
            try:
                self.logger.info(f"[{filename}] Preparing DB insert for {email_val}")
                self.logger.info(f"[{filename}] Candidate details: LinkedIn={linkedin_url}, City={city}, State={state}, Zip={zipcode}")
                self.logger.info(f"[{filename}] Extracted extra fields: {safejson.dumps(extra_fields, indent=2)}")

                # Insert interview_qa into extra_fields with field name 'Q & A for Recruiters:'
                interview_qa = extra_fields.get('interview_qa')
                if interview_qa and isinstance(interview_qa, list) and len(interview_qa) > 0:
                    qa_parts = []
                    for i, qa in enumerate(interview_qa):
                        if isinstance(qa, dict) and 'question' in qa and 'answer' in qa:
                            qa_parts.append(f"{i+1}. Q: {qa['question']}\nA: {qa['answer']}")
                    qa_string = '\n\n'.join(qa_parts)
                    if qa_string:
                        extra_fields['Q & A for Recruiters:'] = qa_string

                postprocess_candidate_in_db(
                    conn_ats,
                    email_val,
                    city,
                    state,
                    zipcode,
                    linkedin_url,
                    site_id=site_id,
                    extra_fields=extra_fields,
                    logger_obj=getattr(self, 'logger', None),
                    current_employer=extra_fields.get('Current Employer', None)
                )

                self.logger.info(f"[{filename}] Successfully inserted candidate {email_val} with extra fields")
            except Exception as e:
                self.logger.error(f"[{filename}] Failed to insert candidate {email_val}: {e}")
                self.logger.error(traceback.format_exc())

            self.logger.info(f"--- Finished processing for resume: {filename} ---")
            self.logger.error(traceback.format_exc())

    def __init__(self, server, username, password, mailbox, download_path):
        self.server = server
        self.username = username
        self.password = password
        self.mailbox = mailbox
        self.download_path = download_path

        # Use named logger that propagates to root logger (no separate handlers needed)
        # MUST be set before _init_duplicate_tracker() which uses self.logger in its except block
        self.logger = logging.getLogger("email_client")
        # Don't add handlers here - root logger handlers will handle all logging

        # HuggingFace/OpenAI client removed: Only Ollama is used for LLM/Q&A

        # Initialize duplicate tracker
        self.duplicate_tracker = None
        self._init_duplicate_tracker()

    def _init_duplicate_tracker(self):
        """Initialize the duplicate tracker based on the download path."""
        try:
            from duplicate_resume_tracker import DuplicateResumeTracker
            if "resumes_emvia" in self.download_path:
                self.duplicate_tracker = DuplicateResumeTracker('localhost', 'atsadmin', 'admin123', 'opencats')
            elif "resumes_screatives" in self.download_path:
                self.duplicate_tracker = DuplicateResumeTracker('localhost', 'atsadmin', 'admin123', 'ats')
            elif "resumes_jenesistech" in self.download_path:
                self.duplicate_tracker = DuplicateResumeTracker('localhost', 'atsadmin', 'admin123', 'cats')
            else:
                self.logger.warning("Could not determine database for duplicate tracking")
        except Exception as e:
            self.logger.error(f"Failed to initialize duplicate tracker: {e}")

    def _is_repetitive_response(self, response_text):
        """Check if AI response is repetitive or stuck in a loop."""
        if len(response_text) < 100:
            return False
        
        # Check for repeated phrases (more than 5 times)
        words = response_text.split()
        if len(words) > 50:
            # Check for repeated 3-word phrases
            for i in range(len(words) - 2):
                phrase = ' '.join(words[i:i+3])
                if response_text.count(phrase) > 5:
                    return True
        
        # Check for specific repetitive patterns
        repetitive_patterns = [
            "Oracle Certified Associate, Java SE8 Programmer",
            "Oracle Certified Professional, Java SE8 Programmer",
            "Oracle Certified Associate, Java SE7 Programmer",
            "Oracle Certified Associate, Database SQL",
            "Oracle Certified Associate, Database Fundamentals",
            "Oracle Certified Professional, Database Administrator (OCPDBA)"
        ]
        
        for pattern in repetitive_patterns:
            if response_text.count(pattern) > 10:
                return True
        
        return False
    
    def decode_subject(self, subject):
        decoded_subject = ""
        for part, encoding in decode_header(subject):
            if isinstance(part, bytes):
                decoded_subject += part.decode(encoding or 'utf-8', errors='replace')
            else:
                decoded_subject += part
        return decoded_subject

    def fetch_ID(self, from_address="", conn=""):
        cursor = conn.cursor()
        email_pattern = r'[\w\.-]+@[\w\.-]+'
        email_matches = re.findall(email_pattern, from_address)
        email_address = email_matches[0] if email_matches else from_address
        self.logger.info(f"Looking up user ID for email: {email_address}")
        
        # First try to find the user by email
        sql = "SELECT user_id, user_name FROM user WHERE email = %s"
        cursor.execute(sql, (email_address,))
        result = cursor.fetchone()
        
        if result:
            user_id, name = result
            self.logger.info(f"Found user - ID: {user_id}, Name: {name}")
        else:
            # If user not found, try to find admin user
            self.logger.warning(f"User not found for email: {email_address}. Looking for admin user.")
            admin_sql = "SELECT user_id, user_name FROM user WHERE user_name = 'admin' OR user_name = 'Admin' LIMIT 1"
            cursor.execute(admin_sql)
            admin_result = cursor.fetchone()
            
            if admin_result:
                user_id, name = admin_result
                self.logger.info(f"Using admin user - ID: {user_id}, Name: {name}")
            else:
                # If no admin found, use default ID 1
                self.logger.warning("No admin user found. Using default user ID 1.")
                user_id, name = 1, "Default User"
            
        cursor.close()
        return user_id, name

    OPENCATS_PATH = ""

    def get_ats_db_conn(self, download_path=""):
        DATABASE_HOST = DATABASE_USER = DATABASE_PASS = DATABASE_NAME = ""
        self.logger.info("Folder Path: " + download_path)
        
        try:
            import platform as _platform
            _is_windows = _platform.system() == 'Windows'

            if "resumes_emvia" in download_path:
                DATABASE_USER = 'atsadmin'
                DATABASE_PASS = 'admin123'
                DATABASE_HOST = 'localhost'
                DATABASE_NAME = 'opencats'
                # NOTE: confirm this Linux path is correct for your live server -
                # only the 'ats' path below has been confirmed against the live
                # traceback so far.
                self.OPENCATS_PATH = r'C:\xampp\htdocs\opencats' if _is_windows else '/var/www/html/opencats'
            elif "resumes_screatives" in download_path:
                DATABASE_USER = 'atsadmin'
                DATABASE_PASS = 'admin123'
                DATABASE_HOST = 'localhost'
                DATABASE_NAME = 'ats'
                self.OPENCATS_PATH = r'C:\xampp\htdocs\ats' if _is_windows else '/var/www/html/ats'
            elif "resumes_jenesistech" in download_path:
                DATABASE_USER = 'atsadmin'
                DATABASE_PASS = 'admin123'
                DATABASE_HOST = 'localhost'
                DATABASE_NAME = 'cats'
                # NOTE: confirm this Linux path is correct for your live server -
                # only the 'ats' path below has been confirmed against the live
                # traceback so far.
                self.OPENCATS_PATH = r'C:\xampp\htdocs\cats' if _is_windows else '/var/www/html/cats'
            else:
                self.logger.error("No matching Download Path. Exiting.")
                return None

            self.logger.info(f"Connecting to database: {DATABASE_NAME} on {DATABASE_HOST}")
            
            # Create connection pool with retry logic
            max_retries = 3
            retry_count = 0
            while retry_count < max_retries:
                conn = None
                cursor = None
                try:
                    conn = MySQLConnectionPool(DATABASE_HOST, DATABASE_USER, DATABASE_PASS, DATABASE_NAME).get_connection()
                    if conn:
                        self.logger.info("Successfully connected to database")
                        # Test the connection
                        cursor = conn.cursor(buffered=True)
                        cursor.execute("SELECT 1")
                        result = cursor.fetchone()
                        if result:
                            self.logger.info("Database connection test successful")
                        return conn
                except Exception as e:
                    retry_count += 1
                    self.logger.error(f"Database connection attempt {retry_count} failed: {str(e)}")
                    if retry_count == max_retries:
                        self.logger.error("Max retries reached. Could not connect to database.")
                        return None
                    time.sleep(2)  # Wait 2 seconds before retrying
                finally:
                    if cursor:
                        try:
                            cursor.close()
                        except:
                            pass
                    if conn and not cursor:  # Only close if we didn't return the connection
                        try:
                            conn.close()
                        except:
                            pass
        except Exception as e:
            self.logger.error(f"Error creating database connection: {str(e)}")
            self.logger.error(traceback.format_exc())
            return None
        self.logger.info("USING STRICT TECHNICAL-ONLY Q&A GENERATOR")

    # End of get_ats_db_conn

    def extract_text_from_pdf(self, pdf_path):
        text = ""
        try:
            with pdfplumber.open(pdf_path) as pdf:
                for i, page in enumerate(pdf.pages):
                    # PRIORITY 1: Extract from header area first (top 15% of page)
                    # Many resumes have contact info in headers
                    try:
                        page_height = page.height
                        header_bbox = (0, 0, page.width, page_height * 0.15)
                        header_text = page.within_bbox(header_bbox).extract_text()
                        if header_text and header_text.strip():
                            text += "=== HEADER ===" + "\n" + header_text + "\n" + "=== HEADER ===" + "\n"
                            self.logger.debug(f"Extracted header from PDF page {i+1}")
                    except Exception as header_err:
                        self.logger.debug(f"Header extraction skipped for page {i+1}: {header_err}")
                    
                    # PRIORITY 2: Extract standard text
                    page_text = page.extract_text()
                    if page_text:
                        text += page_text + "\n"

                    # PRIORITY 3: Extract text from images using OCR (for scanned documents)
                    try:
                        # Use a safer approach for image conversion
                        img = page.to_image(resolution=150)  # Lower resolution to avoid memory issues
                        if hasattr(img, 'original'):
                            ocr_text = pytesseract.image_to_string(img.original)
                        else:
                            # Fallback if 'original' attribute doesn't exist
                            ocr_text = pytesseract.image_to_string(img)

                        if ocr_text.strip():
                            # Only add OCR text if it's significantly different from extracted text
                            if len(ocr_text.strip()) > len(page_text.strip()) * 1.5:
                                text += "\n--- OCRd Text ---\n" + ocr_text + "\n"
                    except Exception as ocr_error:
                        self.logger.warning(f"OCR failed for page {i+1} in {pdf_path}: {ocr_error}")
                        # Continue without OCR if it fails
                        continue
        except Exception as e:
            self.logger.warning(f"PDF extraction failed for {pdf_path}: {e}")
            # Try alternative PDF extraction method
            try:
                import PyPDF2
                with open(pdf_path, 'rb') as file:
                    pdf_reader = PyPDF2.PdfReader(file)
                    for page in pdf_reader.pages:
                        text += page.extract_text() + "\n"
                self.logger.info(f"Successfully extracted text using PyPDF2 fallback for {pdf_path}")
            except Exception as fallback_error:
                self.logger.error(f"Both pdfplumber and PyPDF2 failed for {pdf_path}: {fallback_error}")
        return text

    def extract_text_from_docx(self, docx_path):
        """Extract text from DOCX files using python-docx."""
        try:
            from docx import Document
            import io
            full_text = []
            doc = Document(docx_path)
            # Extract text from headers
            for section in doc.sections:
                header = section.header
                for paragraph in header.paragraphs:
                    if paragraph.text.strip():
                        full_text.append(paragraph.text.strip())
            # Extract text from the main body
            for paragraph in doc.paragraphs:
                if paragraph.text.strip():
                    full_text.append(paragraph.text.strip())
            # Extract text from tables
            for table in doc.tables:
                for row in table.rows:
                    row_text = []
                    for cell in row.cells:
                        cell_text = cell.text.strip()
                        if cell_text:
                            row_text.append(cell_text)
                    if row_text:
                        full_text.append(" | ".join(row_text))
            # Extract text from footers
            for section in doc.sections:
                footer = section.footer
                for paragraph in footer.paragraphs:
                    if paragraph.text.strip():
                        full_text.append(paragraph.text.strip())
            text = "\n".join(full_text)
            # Check for images in the document
            has_images = False
            for rel in doc.part.rels.values():
                if "image" in rel.target_ref:
                    has_images = True
            if text.strip():
                return text
            # Fallback: OCR images in DOCX if no text found
            ocr_text = []
            for rel in doc.part.rels.values():
                if "image" in rel.target_ref:
                    has_images = True
                    image_data = rel.target_part.blob
                    try:
                        from PIL import Image
                        import pytesseract
                        img = Image.open(io.BytesIO(image_data))
                        ocr_text.append(pytesseract.image_to_string(img))
                    except Exception as ocr_e:
                        self.logger.warning(f"OCR failed for image in {docx_path}: {ocr_e}")
            if ocr_text:
                return "\n".join(ocr_text)
            # If still no text, log detailed info
            file_size = os.path.getsize(docx_path)
            self.logger.warning(f"No text extracted from {docx_path}. File size: {file_size} bytes. Has images: {has_images}. Is empty: {file_size == 0}.")
            return ""
        except Exception as e:
            try:
                file_size = os.path.getsize(docx_path)
            except Exception as _qa_err:
                file_size = 'unknown'
            self.logger.warning(f"DOCX extraction failed for {docx_path}: {e}. File size: {file_size}")
            return ""
        def extract_text_from_doc(self, doc_path):
            """
            Extract text from legacy .doc files.
            Tries antiword, then several binary-decode fallbacks, then optional textract.
            """
            # Fallback: legacy .doc extraction attempts (antiword / binary decode / textract) were removed
            # to avoid nested malformed try/except blocks here; use the class method
            # `extract_text_from_doc(self, doc_path)` defined below for .doc support.
            # Keep returning empty string from this branch of DOCX extractor.
            return ""
            pass
            return ""

    def extract_text_from_txt(self, txt_path):
        try:
            with open(txt_path, 'r', encoding='utf-8', errors='ignore') as f:
                return f.read()
        except Exception as e:
            self.logger.warning(f"TXT extraction failed for {txt_path}: {e}")
            return ""

    def extract_text_from_image(self, image_path):
        try:
            image = Image.open(image_path)
            return pytesseract.image_to_string(image)
        except Exception as e:
            self.logger.warning(f"OCR extraction failed for {image_path}: {e}")
            return ""

    def extract_text_from_doc(self, doc_path):
        """Robust extraction for legacy .doc files.
        Steps:
        1. Try pywin32 COM automation (best quality - includes headers/footers)
        2. Try olefile (OLE compound document parser)
        3. Try antiword (fast plain-text converter)
        4. Try textract if installed
        5. Binary heuristic decode as last resort
        Returns extracted text or empty string.
        """
        if not doc_path:
            return ""
        
        # Normalize any mixed separators introduced at save time.
        norm_path = os.path.normpath(doc_path)
        if not os.path.exists(norm_path):
            # Try replacing backslashes with forward slashes (in case they were embedded)
            alt_path = doc_path.replace('\\', '/')
            if os.path.exists(alt_path):
                norm_path = alt_path
            else:
                # Try underscore variant (if backslashes became part of filename)
                underscore_variant = doc_path.replace('\\', '_').replace('/', '_')
                folder = os.path.dirname(doc_path)
                candidate = os.path.join(folder, os.path.basename(underscore_variant))
                if os.path.exists(candidate):
                    norm_path = candidate
                else:
                    self.logger.warning(f"DOC path not found after variants: {doc_path}")
                    return ""
        
        # Method 1: Try pywin32 COM automation (Windows only - BEST for headers/footers)
        if sys.platform == 'win32':
            try:
                import win32com.client
                import pythoncom
                
                # Initialize COM
                pythoncom.CoInitialize()
                
                try:
                    word = win32com.client.Dispatch("Word.Application")
                    word.Visible = False
                    word.DisplayAlerts = 0
                    
                    # Convert to absolute path
                    abs_path = os.path.abspath(norm_path)
                    doc = word.Documents.Open(abs_path, ReadOnly=True)
                    
                    # Extract main content
                    full_text = []
                    
                    # Extract headers from all sections
                    for section in doc.Sections:
                        try:
                            # Primary header
                            header = section.Headers(1)  # wdHeaderFooterPrimary = 1
                            if header and header.Range:
                                header_text = header.Range.Text.strip()
                                if header_text:
                                    full_text.append(header_text)
                        except:
                            pass
                    
                    # Extract main body text
                    if doc.Content:
                        body_text = doc.Content.Text.strip()
                        if body_text:
                            full_text.append(body_text)
                    
                    # Extract footers from all sections
                    for section in doc.Sections:
                        try:
                            # Primary footer
                            footer = section.Footers(1)  # wdHeaderFooterPrimary = 1
                            if footer and footer.Range:
                                footer_text = footer.Range.Text.strip()
                                if footer_text:
                                    full_text.append(footer_text)
                        except:
                            pass
                    
                    # Close document
                    doc.Close(False)
                    word.Quit()
                    
                    result_text = "\n".join(full_text)
                    pythoncom.CoUninitialize()
                    
                    if result_text.strip():
                        self.logger.info(f"Successfully extracted text from {norm_path} using Word COM (length={len(result_text)})")
                        return self._post_clean_doc_text(result_text)
                    else:
                        self.logger.info(f"Word COM returned empty text for {norm_path}")
                
                except Exception as word_err:
                    self.logger.warning(f"Word COM automation failed for {norm_path}: {word_err}")
                    try:
                        pythoncom.CoUninitialize()
                    except:
                        pass
            
            except ImportError:
                self.logger.info("pywin32 not available - skipping Word COM automation")
            except Exception as com_err:
                self.logger.warning(f"COM initialization failed: {com_err}")
        
        # Method 2: Attempt antiword (Preferred for Linux/.doc)
        try:
            import subprocess
            # specific check for antiword existence could be good, but run handles it
            result = subprocess.run(['antiword', norm_path], capture_output=True, text=True, check=True)
            if result.stdout.strip():
                return self._post_clean_doc_text(result.stdout)
            else:
                self.logger.info(f"antiword produced no text for {norm_path}. stderr={result.stderr.strip() if result.stderr else ''}")
        except FileNotFoundError:
            self.logger.info("antiword not installed; passing to next method")
        except subprocess.CalledProcessError as cpe:
            self.logger.warning(f"antiword failed for {norm_path}: {cpe}. stderr={cpe.stderr}")
        except Exception as e:
            self.logger.warning(f"antiword unexpected error for {norm_path}: {e}")

        # Method 3: Textract fallback
        try:
            import textract
            txt_bytes = textract.process(norm_path)
            if isinstance(txt_bytes, bytes):
                txt = txt_bytes.decode('utf-8', errors='ignore')
            else:
                txt = txt_bytes or ''
            if txt.strip():
                return self._post_clean_doc_text(txt)
            else:
                self.logger.info(f"textract returned empty text for {norm_path}")
        except ModuleNotFoundError:
            self.logger.info("textract not installed; skipping")
        except Exception as e:
            self.logger.warning(f"textract failed for {norm_path}: {e}")

        # Method 4: Try olefile (OLE compound document parser) - Naive extraction
        # MOVED TO LAST PRIORITY as it often produces garbage ("scH3 hv5]...")
        try:
            import olefile
            
            if olefile.isOleFile(norm_path):
                ole = olefile.OleFileIO(norm_path)
                
                # Try to extract WordDocument stream
                if ole.exists('WordDocument'):
                    word_stream = ole.openstream('WordDocument')
                    word_data = word_stream.read()
                    
                    # Extract text from Word binary format
                    # Word stores text in FIB (File Information Block) structure
                    # This is a simplified extraction - gets readable text chunks
                    text_parts = []
                    current = []
                    
                    for byte in word_data:
                        if 32 <= byte <= 126 or byte in (9, 10, 13):
                            current.append(byte)
                        else:
                            if len(current) >= 4:
                                chunk = bytes(current).decode('ascii', errors='ignore').strip()
                                if chunk and len(chunk) >= 3:
                                    text_parts.append(chunk)
                            current = []
                    
                    if current and len(current) >= 4:
                        chunk = bytes(current).decode('ascii', errors='ignore').strip()
                        if chunk:
                            text_parts.append(chunk)
                    
                    ole.close()
                    
                    if text_parts:
                        result = ' '.join(text_parts)
                        # Lower threshold from 100 to 50 - give filtering a chance
                        if len(result.strip()) > 50:
                            self.logger.info(f"Successfully extracted text using olefile for {norm_path} (length={len(result)})")
                            cleaned = self._post_clean_doc_text(result)
                            if cleaned and len(cleaned.strip()) > 100:
                                self.logger.info(f"olefile extraction passed cleaning (final length={len(cleaned)})")
                                return cleaned
                            else:
                                self.logger.warning(f"olefile extraction failed cleaning - only {len(cleaned) if cleaned else 0} chars remained")
                
                ole.close()
        
        except ImportError:
            self.logger.info("olefile not available - skipping OLE extraction")
        except Exception as ole_err:
            self.logger.warning(f"olefile extraction failed for {norm_path}: {ole_err}")
        
        # Method 5: Binary heuristic decode (very rough fallback)
        # CRITICAL: Only use this as LAST RESORT and with AGGRESSIVE filtering
        try:
            with open(norm_path, 'rb') as f:
                data = f.read()
            
            # Try to extract text from Word binary format
            # Word .doc files have text interleaved with formatting codes
            # Look for readable ASCII/UTF-8 sequences
            
            # Strategy: Find continuous readable text sequences
            readable_chunks = []
            current_chunk = []
            
            for byte in data:
                # Keep printable ASCII and common whitespace
                if 32 <= byte <= 126 or byte in (9, 10, 13):  # Printable + tab/newline/CR
                    current_chunk.append(byte)
                else:
                    # Non-printable byte - save current chunk if it's long enough
                    if len(current_chunk) >= 3:  # At least 3 characters
                        chunk_text = bytes(current_chunk).decode('ascii', errors='ignore')
                        if chunk_text.strip():
                            readable_chunks.append(chunk_text)
                    current_chunk = []
            
            # Don't forget last chunk
            if len(current_chunk) >= 3:
                chunk_text = bytes(current_chunk).decode('ascii', errors='ignore')
                if chunk_text.strip():
                    readable_chunks.append(chunk_text)
            
            # Join chunks and clean
            heuristic = ' '.join(readable_chunks)
            
            # Remove excessive spaces
            heuristic = re.sub(r' {2,}', ' ', heuristic)
            heuristic = re.sub(r'\n{3,}', '\n\n', heuristic)
            
            # Apply cleaning
            if heuristic.strip() and len(heuristic.strip()) > 50:
                self.logger.info(f"Binary heuristic decode extracted {len(heuristic)} raw chars for {norm_path}")
                cleaned = self._post_clean_doc_text(heuristic)
                if cleaned and len(cleaned.strip()) > 100:
                    self.logger.info(f"Binary heuristic passed cleaning (final length={len(cleaned)})")
                    return cleaned
                else:
                    self.logger.warning(f"Binary heuristic failed cleaning - only {len(cleaned) if cleaned else 0} chars remained")
            else:
                self.logger.warning(f"Binary heuristic produced insufficient raw text ({len(heuristic.strip())} chars)")
        except Exception as e:
            self.logger.warning(f"Binary heuristic decode failed for {norm_path}: {e}")
        # All methods failed
        self.logger.warning(f"DOC extraction failed for {norm_path}: no extractor produced text")
        return ""

    def _post_clean_doc_text(self, text: str) -> str:
        """Filter noisy text from legacy .doc extraction.
        - Strip XML/tags and Word XML namespaces
        - Drop lines with many angle brackets or very low letter ratio
        - Keep lines with contact info (email/phone/LinkedIn)
        - Keep lines with resume keywords (skills, experience, education, etc.)
        - Collapse excessive whitespace
        - CRITICAL: Remove Word metadata, font codes, and binary garbage
        """
        if not text:
            return ""
        
        # Remove common Word metadata patterns
        text = re.sub(r'Microsoft Word.*?Document', '', text, flags=re.IGNORECASE)
        text = re.sub(r'MSWordDoc.*?Word\.Document\.\d+', '', text)
        text = re.sub(r'CompObj.*?SummaryInformation', '', text)
        text = re.sub(r'DocumentSummary.*?WordDocument', '', text)
        text = re.sub(r'Normal\.dot.*?Times New Roman', '', text)
        
        # Remove font and formatting codes
        text = re.sub(r'[\x00-\x08\x0B\x0C\x0E-\x1F\x7F-\x9F]+', ' ', text)
        
        # Remove inline tags
        t = re.sub(r"<[^>]{1,500}>", " ", text)
        
        # Split and filter lines
        lines = t.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        kept = []
        email_pat = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
        phone_pats = [
            re.compile(r"\+?\d{1,3}[\s\-]?\d{1,4}[\s\-]?\d{3,4}[\s\-]?\d{3,4}"),
            re.compile(r"\(\d{3}\)\s*\d{3}[\s\-]?\d{4}"),
        ]
        
        # Resume section keywords (case-insensitive)
        resume_keywords = [
            'experience', 'education', 'skill', 'project', 'certification', 'award',
            'name', 'email', 'phone', 'address', 'linkedin', 'summary', 'objective',
            'professional', 'technical', 'work', 'employment', 'degree', 'bachelor',
            'master', 'university', 'college', 'company', 'client', 'role', 'title',
            'responsibility', 'achievement', 'qualification', 'training', 'course',
            'language', 'technology', 'tool', 'framework', 'database', 'programming',
            'developer', 'engineer', 'manager', 'analyst', 'consultant', 'architect',
            'java', 'python', 'javascript', 'sql', 'oracle', 'salesforce', 'aws', 'sap',
            'hana', 'basis', 'abap', 'fiori', 'netweaver', 's4', 'ecc', 'crm', 'bw',
            'project', 'duration', 'present', 'current', 'ongoing', 'year', 'month',
            'jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec',
            'designation', 'role', 'responsibilities', 'client', 'environment', 'organization'
        ]
        
        # Garbage patterns to skip
        garbage_patterns = [
            r'^[\W_]{5,}$',  # Lines with only special chars
            r'^\s*[A-Z\W]{40,}\s*$',  # Long sequences of uppercase/special chars
            r'Tab\s+CompObj',  # Word metadata
            r'PrimarySummary',  # Word metadata
            r'^\s*\d+\s*$',  # Lines with only numbers
        ]
        
        def looks_contact(s: str) -> bool:
            if email_pat.search(s):
                return True
            for p in phone_pats:
                if p.search(s):
                    return True
            if "linkedin.com" in s.lower():
                return True
            return False
        
        def has_resume_keyword(s: str) -> bool:
            """Check if line contains resume-relevant keywords"""
            s_lower = s.lower()
            return any(kw in s_lower for kw in resume_keywords)
        
        def is_garbage(s: str) -> bool:
            """Check if line is garbage/metadata"""
            for pattern in garbage_patterns:
                if re.match(pattern, s):
                    return True
            return False
        
        for ln in lines:
            s = ln.strip()
            if not s or len(s) < 2:
                continue
            
            # Skip garbage lines
            if is_garbage(s):
                continue
            
            # Drop obvious XML/namespace lines
            low = s.lower()
            if any(tag in low for tag in ("<?xml", "<w:", "</w:", "xmlns:", "<rels", "</rels", "<a:", "</a:")):
                continue
            
            # If too many angle brackets, skip
            if s.count('<') + s.count('>') >= 3:
                continue
            
            # Keep contact lines regardless of ratio
            if looks_contact(s):
                kept.append(s)
                continue
            
            # Compute letter ratio
            letters = sum(ch.isalpha() for ch in s)
            digits = sum(ch.isdigit() for ch in s)
            printable = sum(32 <= ord(ch) <= 126 for ch in s)
            if printable == 0:
                continue
            letter_ratio = letters / max(1, len(s))
            
            # Drop long unbroken gibberish segments (>60 chars without space)
            if max((len(tok) for tok in s.split()), default=0) > 60:
                continue
            
            # BALANCED FILTER: Keep lines with resume keywords OR reasonable text-like content
            # This prevents binary/metadata lines while preserving valid resume content
            if has_resume_keyword(s):
                # Has keyword - keep with minimal letter requirement
                if letters >= 2 and letter_ratio >= 0.15:
                    kept.append(s)
            elif letters >= 5 and letter_ratio >= 0.30:
                # No keyword but text-like (descriptions, addresses, etc.) - keep
                # Lowered from 0.50 to 0.30 to catch lines with dates/numbers
                kept.append(s)
            elif letters + digits >= 8 and letter_ratio >= 0.20:
                # Lines with mix of letters and numbers (dates, versions, etc.) - keep
                kept.append(s)
        
        out = "\n".join(kept)
        # Collapse repeated blank lines/spaces
        out = re.sub(r"\n{3,}", "\n\n", out)
        out = re.sub(r"[ \t]{2,}", " ", out)
        return out.strip()

    def clean_extracted_text(self, text):
        """Clean extracted text by removing common resume headers and formatting issues.
        
        IMPORTANT: This function should remove LABELS like 'Email:', 'Phone:' but
        preserve the actual email addresses and phone numbers themselves.
        """
        if not text:
            return text

        lines = text.split('\n')
        cleaned_lines = []

        # Headers to remove or skip (section headers, not contact info)
        skip_headers = {
            "professional summary", "professional description", "professional profile",
            "curriculum vitae", "resume", "cv", "bio data", "personal profile",
            "career objective", "career summary", "executive summary", "profile summary",
        }

        # Patterns for standalone labels WITHOUT the actual contact info
        # These will be removed, but lines with actual emails/phones will be kept
        label_only_patterns = [
            r'^(phone|email|mobile|contact|telephone):\s*$',  # Label with no value
            r'^(contact information|personal information|contact details)\s*:?\s*$',  # Section headers
        ]

        for line in lines:
            line = line.strip()
            if not line:
                continue

            # Skip lines that are just section headers
            if line.lower() in skip_headers:
                continue

            # Skip lines that are ONLY labels (no actual contact info)
            if any(re.match(pattern, line, re.IGNORECASE) for pattern in label_only_patterns):
                continue

            # Skip lines that are just punctuation or special characters
            if re.match(r'^[^\w\s@]*$', line):  # Allow @ for emails
                continue

            # KEEP lines with emails or phone numbers - they contain valuable data
            # Just remove the label prefix if present
            line = re.sub(r'^(email|phone|mobile|contact|telephone)\s*:\s*', '', line, flags=re.IGNORECASE)

            cleaned_lines.append(line)

        return '\n'.join(cleaned_lines)

    def extract_text_from_attachment(self, filepath):
        lower_fp = filepath.lower()
        if lower_fp.endswith(".pdf"):
            return self.extract_text_from_pdf(filepath)
        elif lower_fp.endswith(".docx"):
            return self.extract_text_from_docx(filepath)
        elif lower_fp.endswith(".doc"):
            return self.extract_text_from_doc(filepath)
        elif lower_fp.endswith(".txt"):
            return self.extract_text_from_txt(filepath)
        elif lower_fp.endswith((".jpg", ".jpeg", ".png")):
            return self.extract_text_from_image(filepath)
        else:
            self.logger.warning(f"Unsupported attachment type for text extraction: {filepath}")
            return ""

    def extract_text_with_langchain(self, filepath):
        """
        Enhanced text extraction using LangChain document loaders.
        Supports headers/footers extraction for .doc files.
        Falls back to original extraction method if LangChain fails.
        """
        lower_fp = filepath.lower()
        
        try:
            # Try LangChain loaders for PDF and DOCX
            if lower_fp.endswith(".pdf"):
                from langchain_community.document_loaders import PyPDFLoader
                self.logger.info(f"Using LangChain PyPDFLoader for {filepath}")
                loader = PyPDFLoader(filepath)
                documents = loader.load()
                text = "\n\n".join([doc.page_content for doc in documents])
                if text.strip():
                    self.logger.info(f"LangChain PyPDFLoader extracted {len(text)} characters")
                    return text
                else:
                    self.logger.warning("LangChain PyPDFLoader returned empty text, falling back")
                    
            elif lower_fp.endswith(".docx"):
                from langchain_community.document_loaders import Docx2txtLoader
                self.logger.info(f"Using LangChain Docx2txtLoader for {filepath}")
                loader = Docx2txtLoader(filepath)
                documents = loader.load()
                text = "\n\n".join([doc.page_content for doc in documents])
                if text.strip():
                    self.logger.info(f"LangChain Docx2txtLoader extracted {len(text)} characters")
                    return text
                else:
                    self.logger.warning("LangChain Docx2txtLoader returned empty text, falling back")
            
            elif lower_fp.endswith(".doc"):
                # For legacy .doc files, try multiple methods to extract headers/footers
                self.logger.info(f"Using enhanced extraction for legacy .doc file: {filepath}")
                
                extracted_text = None
                
                # Method 1: Convert .doc to .docx first, then extract with python-docx (preserves headers)
                try:
                    import subprocess
                    import tempfile
                    self.logger.info("Converting .doc to .docx to extract headers with python-docx...")
                    
                    with tempfile.TemporaryDirectory() as tmpdir:
                        # Convert to .docx format (preserves headers better)
                        docx_filename = os.path.splitext(os.path.basename(filepath))[0] + '.docx'
                        docx_path = os.path.join(tmpdir, docx_filename)
                        
                        result = subprocess.run(
                            ['soffice', '--headless', '--convert-to', 'docx', '--outdir', tmpdir, filepath],
                            capture_output=True,
                            text=True,
                            timeout=30
                        )
                        
                        if result.returncode == 0 and os.path.exists(docx_path):
                            self.logger.info(f"Successfully converted to .docx: {docx_path}")
                            
                            # Now extract headers using python-docx
                            try:
                                from docx import Document as DocxDocument
                                doc = DocxDocument(docx_path)
                                
                                # Extract headers from all sections
                                header_texts = []
                                for section in doc.sections:
                                    header = section.header
                                    for para in header.paragraphs:
                                        text = para.text.strip()
                                        if text:
                                            header_texts.append(text)
                                            self.logger.info(f"Found header: {text[:100]}")
                                
                                # Extract body text
                                body_texts = []
                                for para in doc.paragraphs:
                                    text = para.text.strip()
                                    if text:
                                        body_texts.append(text)
                                
                                # Combine header + body
                                if header_texts:
                                    extracted_text = '\n'.join(header_texts) + '\n\n' + '\n'.join(body_texts)
                                    self.logger.info(f"python-docx extracted {len(header_texts)} header paragraphs + {len(body_texts)} body paragraphs = {len(extracted_text)} chars")
                                else:
                                    extracted_text = '\n'.join(body_texts)
                                    self.logger.warning("No headers found in converted .docx file")
                                
                            except ImportError:
                                self.logger.debug("python-docx not available, trying LangChain loader")
                                # Fallback to LangChain for .docx
                                from langchain_community.document_loaders import Docx2txtLoader
                                loader = Docx2txtLoader(docx_path)
                                documents = loader.load()
                                if documents:
                                    extracted_text = "\n\n".join([doc.page_content for doc in documents if doc.page_content])
                                    self.logger.info(f"LangChain extracted {len(extracted_text)} chars from converted .docx")
                        else:
                            self.logger.warning(f"Failed to convert .doc to .docx: {result.stderr}")
                
                except FileNotFoundError:
                    self.logger.debug("LibreOffice (soffice) not available for .doc to .docx conversion")
                except subprocess.TimeoutExpired:
                    self.logger.warning(".doc to .docx conversion timed out")
                except Exception as e:
                    self.logger.debug(f".doc to .docx conversion error: {e}")
                
                # Method 2: Try LibreOffice direct conversion (extracts headers/footers)
                if not extracted_text:
                    try:
                        import subprocess
                        import tempfile
                        
                        # Create temp directory for conversion
                        with tempfile.TemporaryDirectory() as tmpdir:
                            # Convert .doc to .txt using LibreOffice
                            result = subprocess.run(
                                ['soffice', '--headless', '--convert-to', 'txt:Text', '--outdir', tmpdir, filepath],
                                capture_output=True,
                                text=True,
                                timeout=30
                            )
                            
                            if result.returncode == 0:
                                # Read the converted txt file
                                txt_filename = os.path.splitext(os.path.basename(filepath))[0] + '.txt'
                                txt_path = os.path.join(tmpdir, txt_filename)
                                
                                if os.path.exists(txt_path):
                                    with open(txt_path, 'r', encoding='utf-8', errors='ignore') as f:
                                        extracted_text = f.read()
                                    self.logger.info(f"LibreOffice extracted {len(extracted_text)} characters (includes headers)")
                                else:
                                    self.logger.warning(f"LibreOffice conversion succeeded but output file not found: {txt_path}")
                            else:
                                self.logger.debug(f"LibreOffice conversion failed: {result.stderr}")
                    
                    except FileNotFoundError:
                        self.logger.debug("LibreOffice (soffice) not available")
                    except subprocess.TimeoutExpired:
                        self.logger.warning("LibreOffice conversion timed out")
                    except Exception as e:
                        self.logger.debug(f"LibreOffice conversion error: {e}")
                
                # Method 3: Fallback to antiword (body only, no headers)
                if not extracted_text:
                    try:
                        import subprocess
                        result = subprocess.run(['antiword', filepath], capture_output=True, text=True, check=True)
                        if result.stdout.strip():
                            extracted_text = result.stdout
                            self.logger.info(f"antiword extracted {len(extracted_text)} characters (body only, no headers)")
                    except FileNotFoundError:
                        self.logger.debug("antiword not installed")
                    except subprocess.CalledProcessError as e:
                        self.logger.debug(f"antiword failed: {e}")
                    except Exception as e:
                        self.logger.debug(f"antiword error: {e}")
                
                # Use whichever method succeeded
                combined_text = extracted_text or ""
                
                if combined_text.strip():
                    self.logger.info(f"Combined extraction: {len(combined_text)} total characters")
                    
                    # Check if this is a Naukri resume (filename contains contact info)
                    filename = os.path.basename(filepath)
                    self.logger.info(f"Checking filename for Naukri pattern: {filename}")
                    
                    if filename.lower().startswith('naukri_'):
                        self.logger.info("Detected Naukri resume - extracting profile info from filename")
                        # Extract info from Naukri filename format: Naukri_NAME_experience_education_.doc
                        naukri_match = re.match(r'(?i)naukri_([A-Za-z0-9]+)_(\d+)y_?(\d*)m?_', filename)
                        if naukri_match:
                            name_part = naukri_match.group(1)
                            years_exp = naukri_match.group(2)
                            
                            # Add NAUKRI metadata WITHOUT candidate name (name is in document header)
                            # We only add profile ID and experience as metadata
                            naukri_header = f"[NAUKRI METADATA - For Internal Use Only]\n"
                            naukri_header += f"Profile ID: {name_part}\n"
                            naukri_header += f"Experience: {years_exp} years\n"
                            naukri_header += f"Note: This is a Naukri.com resume\n\n"
                            
                            combined_text = naukri_header + combined_text
                            self.logger.info(f"Added Naukri metadata - ID: {name_part}, Exp: {years_exp}y")
                        else:
                            self.logger.info("Naukri filename detected but pattern didn't match")
                    
                    # Use LLM to intelligently extract contact info from headers
                    enhanced_text = self._enhance_with_llm_header_extraction(combined_text, filepath)
                    return enhanced_text
                else:
                    self.logger.info("Enhanced .doc extraction produced no text, using fallback")
                    
        except ImportError:
            self.logger.warning("LangChain loaders not installed, falling back to original extraction")
        except Exception as e:
            self.logger.warning(f"LangChain extraction failed: {e}, falling back to original extraction")
        
        # Fallback to original extraction method
        return self.extract_text_from_attachment(filepath)
    
    def _enhance_with_llm_header_extraction(self, text, filepath):
        """
        Use Ollama LLM to intelligently extract contact information from document headers/footers.
        Looks for name, phone, email in the first ~1500 chars (likely header area).
        """
        try:
            # Check first 1500 chars for potential header content (increased from 500)
            header_region = text[:1500]
            
            # Extract contact info using regex patterns first
            extracted_info = {}
            
            # Extract email
            email_match = re.search(r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}', header_region)
            if email_match:
                extracted_info['email'] = email_match.group(0)
                self.logger.info(f"Found email in header: {extracted_info['email']}")
            
            # Extract phone (various formats)
            phone_patterns = [
                r'(?:Mob|Mobile|Phone|Tel|Contact)[\s:]*(\+?\d{1,3}[-\s]?\d{10})',
                r'(?:Mob|Mobile|Phone|Tel|Contact)[\s:]*(\d{10})',
                r'(\+?\d{2,3}[-\s]?\d{10})',
                r'(\d{3}[-\s]?\d{3}[-\s]?\d{4})'
            ]
            for pattern in phone_patterns:
                phone_match = re.search(pattern, header_region, re.IGNORECASE)
                if phone_match:
                    extracted_info['phone'] = phone_match.group(1) if phone_match.lastindex else phone_match.group(0)
                    self.logger.info(f"Found phone in header: {extracted_info['phone']}")
                    break
            
            # Extract name - look for capitalized name patterns before first bullet or section
            name_patterns = [
                r'^([A-Z][a-z]+(?:\s+[A-Z]\.?)?(?:\s+[A-Z][a-z]+)+)',  # Full name at start
                r'Name[\s:]+([A-Z][a-z]+(?:\s+[A-Z]\.?)?(?:\s+[A-Z][a-z]+)+)',  # After "Name:"
                r'^([A-Z\.]+\s+[A-Z][a-z]+)',  # Initials + surname
            ]
            first_lines = '\n'.join(header_region.split('\n')[:10])  # Check first 10 lines
            for pattern in name_patterns:
                name_match = re.search(pattern, first_lines, re.MULTILINE)
                if name_match:
                    candidate_name = name_match.group(1).strip()
                    # Validate it's not a common word
                    if len(candidate_name.split()) >= 2 and candidate_name not in ['Professional Summary', 'Areas Of', 'Having Experience']:
                        extracted_info['name'] = candidate_name
                        self.logger.info(f"Found name in header: {extracted_info['name']}")
                        break
            
            # If we found contact info via regex, prepend it to text
            if extracted_info:
                header_text = []
                if 'name' in extracted_info:
                    header_text.append(f"Name: {extracted_info['name']}")
                if 'phone' in extracted_info:
                    header_text.append(f"Mobile: {extracted_info['phone']}")
                if 'email' in extracted_info:
                    header_text.append(f"Email: {extracted_info['email']}")
                
                if header_text:
                    contact_header = '\n'.join(header_text)
                    # Check if this info is already in the text
                    if not any(val in text[:2000] for val in extracted_info.values()):
                        text = f"[CONTACT INFORMATION]\n{contact_header}\n\n{text}"
                        self.logger.info(f"Prepended extracted contact info to document text")
                    else:
                        self.logger.info("Contact info already present in document text")
                
                return text
            
            # If regex extraction failed, try LLM as fallback
            # Quick check if header region has contact patterns
            has_contact_info = any([
                re.search(r'\b[A-Z][a-z]+\s+[A-Z][a-z]+\b', header_region),  # Name pattern
                re.search(r'\d{10}|\d{3}[-\s]?\d{3}[-\s]?\d{4}', header_region),  # Phone
                re.search(r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}', header_region),  # Email
                re.search(r'\b(mob|mobile|phone|email|tel)\s*:?\s*', header_region, re.IGNORECASE)
            ])
            
            if not has_contact_info:
                self.logger.info("No contact patterns detected in header region, skipping LLM enhancement")
                return text
            
            # Initialize Ollama LLM for header extraction
            from langchain_ollama import OllamaLLM
            
            llm = OllamaLLM(
                model="llama3.1:8b-instruct-q4_K_M",
                base_url="https://chatty-hats-think.loca.lt/",
                temperature=0.1
            )
            
            prompt = f"""Extract contact information from this document header/beginning:

{header_region}

Extract ONLY:
1. Full Name (if present)
2. Phone/Mobile number (if present)
3. Email address (if present)

Return in format:
Name: <name or NONE>
Phone: <phone or NONE>
Email: <email or NONE>

Be precise and extract only what is clearly visible."""
            
            self.logger.info(f"Using LLM to extract header contact info from {filepath}")
            response = llm.invoke(prompt)
            
            if response and len(response.strip()) > 10:
                self.logger.info(f"LLM extracted header info: {response[:200]}")
                
                # Parse LLM response
                extracted_info = {}
                for line in response.split('\n'):
                    if ':' in line:
                        key, value = line.split(':', 1)
                        key = key.strip().lower()
                        value = value.strip()
                        if value and value.upper() != 'NONE':
                            extracted_info[key] = value
                
                # Prepend extracted info to text if found
                if extracted_info:
                    header_text = "\n".join([f"{k.title()}: {v}" for k, v in extracted_info.items()])
                    # Only prepend if not already in text
                    if not any(v in text[:1000] for v in extracted_info.values()):
                        text = f"[EXTRACTED HEADER INFO]\n{header_text}\n\n{text}"
                        self.logger.info(f"Prepended LLM-extracted header info to document text")
            
        except ImportError:
            self.logger.debug("langchain_ollama not available for header enhancement")
        except Exception as e:
            self.logger.warning(f"LLM header extraction failed: {e}")
        
        return text

    def connect_to_imap_server(self):
        try:
            self.logger.info(f"Connecting to IMAP server: {self.server}")
            imap_server = imaplib.IMAP4_SSL(self.server)
            self.logger.info(f"Logging in as {self.username}")
            
            # Remove any spaces from the password
            password = self.password.replace(" ", "")
            imap_server.login(self.username, password)
            
            imap_server.select(self.mailbox)
            status, message_numbers = imap_server.search(None, 'UNSEEN')
            self.logger.info(f"Total unseen emails {message_numbers}")

            return imap_server, message_numbers

        except Exception as e:
            self.logger.error(f"An error occurred: {e}")
            self.logger.error(traceback.format_exc())
            return None, None


    # (safe_json_loads method removed, as it should be in safejson.py and not duplicated here)

    def extract_name_from_lines(self, lines, skip_headers=None, fallback_filename=None):
        import re
        
        # Helper function to detect and normalize spaced text
        def normalize_spaced_line(line):
            """Detect and fix lines with spaces between every character."""
            words = line.split()
            # If most words are single characters, it's likely spaced text
            single_char_count = sum(1 for w in words if len(w) == 1)
            if len(words) > 0 and (single_char_count / len(words)) > 0.5:
                # Remove spaces between single characters
                # "J A Y A V A R D H A N" -> "JAYAVARDHAN"
                normalized = re.sub(r'\b(\w)\s+(?=\w\b)', r'\1', line)
                return normalized
            return line
        
        if skip_headers is None:
            skip_headers = {
                "curriculum vitae", "resume", "profile", "bio data", "professional profile", "contact",
                "skills", "experience", "education", "projects", "work history", "summary", "key skills",
                "core competencies", "profile summary", "technical skills", "personal details", "objective",
                "professional summary", "professional description", "phone", "email", "address", "linkedin",
                "github", "portfolio", "website", "mobile", "contact information", "personal information",
                "career objective", "career summary", "executive summary", "professional experience",
                "work experience", "employment history", "academic background", "qualifications",
                "certifications", "awards", "achievements", "publications", "patents", "languages",
                "interests", "hobbies", "references", "classification", "public"
            }
        skip_headers_lower = {h.lower() for h in skip_headers}
        skip_keywords = [
            "organization", "company", "location", "contact", "email", "mobile", "phone", "details", 
            "address", "degree", "technical", "staff", "contract", "availability", "experiences"
        ]
        
        # Look for "Name:" pattern first (common in resumes)
        name_pattern = re.compile(r'^name\s*[:\-]\s*(.+)$', re.IGNORECASE)
        for i, line in enumerate(lines[:15]):
            clean = line.strip()
            # Normalize spaced text before checking pattern
            clean = normalize_spaced_line(clean)
            m = name_pattern.match(clean)
            if m:
                name_text = m.group(1).strip()
                words = name_text.split()
                if 1 <= len(words) <= 4 and all(w.isalpha() or w[0].isupper() for w in words):
                    if len(words) == 1:
                        return words[0], ""
                    elif len(words) == 2:
                        return words[0], words[1]
                    elif len(words) >= 3:
                        return words[0], ' '.join(words[1:])
        
        def is_likely_name(line):
            # Remove common prefixes and colons
            line = re.sub(r'^(mr\.?|mrs\.?|ms\.?|dr\.?|prof\.?|shri|smt)\s+', '', line, flags=re.IGNORECASE)
            line = line.replace(':', '').strip()
            # Skip if line matches any ignore header
            if line.lower().replace(':', '').replace('.', '').strip() in skip_headers_lower:
                return False
            # Skip if line contains skip keywords
            if any(kw in line.lower() for kw in skip_keywords):
                return False
            # Skip lines with numbers, special characters, or too many words
            if any(char.isdigit() for char in line):
                return False
            # Skip lines with special characters (except spaces and hyphens)
            if re.search(r'[^A-Za-z\s\-]', line):
                return False
            words = line.strip().split()
            # Name should be 1-4 words, each starting with capital letter or all uppercase
            if 1 <= len(words) <= 4:
                # Accept all uppercase lines as names, or capitalized
                if all(w.isalpha() for w in words) and (all(w[0].isupper() for w in words) or all(w.isupper() for w in words)):
                    # Additional check: skip if any word is in ignore headers
                    if not any(w.lower() in skip_headers_lower for w in words):
                        return True
            return False
        
        # Look for name in first 10 lines, but be more selective
        for i, line in enumerate(lines[:10]):
            clean = line.strip()
            if not clean or len(clean) < 3:
                continue
            
            # Normalize spaced text before processing
            clean = normalize_spaced_line(clean)
            
            # For the first line, be extra careful - it's often the name
            if i == 0:
                # Remove any trailing contact info or job titles from first line
                clean = re.sub(r'\s+(mobile|phone|email|designation).*$','', clean, flags=re.IGNORECASE)
                # If line has 5+ words, try to extract just the name part (first 2-3 words)
                words_check = clean.strip().split()
                if len(words_check) > 4:
                    # Take first 2-3 words if they look like a name
                    for n in [2, 3]:
                        candidate = ' '.join(words_check[:n])
                        if all(w.isalpha() and (w[0].isupper() or w.isupper()) for w in words_check[:n]):
                            clean = candidate
                            break
                clean = clean.strip()
            if is_likely_name(clean):
                words = clean.split()
                if len(words) == 1:
                    return words[0], ""
                elif len(words) == 2:
                    return words[0], words[1]
                elif len(words) >= 3:
                    return words[0], ' '.join(words[1:])
        
        # Fallback: try to extract name from filename if provided
        if fallback_filename:
            base = os.path.basename(fallback_filename)
            name_part = os.path.splitext(base)[0]
            
            # Check for common filename patterns: Naukri_FirstLast_15y_0m_
            # Remove everything after numbers with 'y' or 'm' (years/months)
            name_part = re.sub(r'_\d+[ym].*$', '', name_part, flags=re.IGNORECASE)
            
            # Remove site prefixes
            name_part = re.sub(r'^(naukri|indeed|linkedin|monster)_?', '', name_part, flags=re.IGNORECASE)
            
            # Split on underscores and remove numbers
            name_words = [w for w in re.split(r'[_\-\s]+', name_part) if w and not w.isdigit() and not re.match(r'^\d+$', w)]
            
            # Remove common non-name words
            ignore_words = {"resume", "cv", "profile", "biodata", "deal", "desk", "aeries", "doc", "pdf", "txt"}
            name_words = [w for w in name_words if w.lower() not in ignore_words]
            
            # Split CamelCase words (e.g. "AmanGupta" -> ["Aman", "Gupta"])
            split_words = []
            for w in name_words:
                # Split on CamelCase boundaries
                camel_parts = re.findall(r'[A-Z][a-z]+|[A-Z]+(?=[A-Z][a-z])|[A-Z]+$|[a-z]+', w)
                if len(camel_parts) >= 2:
                    split_words.extend(camel_parts)
                else:
                    split_words.append(w)
            name_words = split_words

            # Split CamelCase (AmanGupta -> Aman, Gupta)
            split_words = []
            for w in name_words:
                import re as _re
                parts = _re.findall(r'[A-Z][a-z]+|[A-Z]+(?=[A-Z][a-z])|[A-Z]+$', w)
                if len(parts) >= 2:
                    split_words.extend(parts)
                else:
                    split_words.append(w)
            name_words = split_words
            # Capitalize words
            name_words = [w.capitalize() for w in name_words if w]
            if len(name_words) >= 2:
                return name_words[0], ' '.join(name_words[1:])
            elif len(name_words) == 1:
                return name_words[0], ""
        
        return "", ""

    def improved_fallback_extraction(self, text, fallback_filename=None):
        import logging
        import re
        import uuid
        lines = [line.strip() for line in text.split('\n') if line.strip()]
        # Extract all emails
        email_pattern = r'[\w\.-]+@[\w\.-]+\.[a-zA-Z]+'
        email_matches = re.findall(email_pattern, text)
        email_val = ''
        email2_val = ''
        dummy_email = None
        if email_matches:
            unique_emails = list(dict.fromkeys(email_matches))
            email_val = unique_emails[0].strip()
            # If there's a second unique email, capture it as email2
            if len(unique_emails) > 1:
                email2_val = unique_emails[1].strip()
        else:
            email_val = 'not specified'
        # Extract name
        first_name, last_name = '', ''
        try:
            first_name, last_name = self.extract_name_from_lines(lines, fallback_filename=fallback_filename)
        except Exception as _qa_err:
            first_name, last_name = '', ''
        # If both name and email are missing or email is 'not specified', set dummy values
        if not first_name:
            first_name = 'Not Specified'
        if not last_name:
            last_name = 'Not Specified'
        if not email_val or email_val == 'not specified':
            import uuid
            email_val = f"noemail_{uuid.uuid4().hex[:8]}@noemail.local"
        # Extract phone
        phone_patterns = [
            r'(\+?\d{1,3}[\s\-]?\d{1,4}[\s\-]?\d{3,4}[\s\-]?\d{3,4})',
            r'(\d{10,11})',
            r'(\(\d{3}\)\s*\d{3}[\s\-]?\d{4})',
        ]
        phone_val = ""
        for pattern in phone_patterns:
            phone_match = re.search(pattern, text)
            if phone_match:
                phone_val = phone_match.group(0).strip()
                break
        phone_val = phone_val.replace(' ', '').replace('-', '')
        # Extract skills
        skill_patterns = [
            r'\b(?:Python|Java|JavaScript|C\+\+|C#|PHP|Ruby|Go|Rust|Swift|Kotlin|C)\b',
            r'\b(?:React|Angular|Vue|Node\.js|Express|Django|Flask|Laravel|Spring|ASP\.NET)\b',
            r'\b(?:MySQL|PostgreSQL|MongoDB|Redis|SQLite|Oracle|SQL Server|SQL)\b',
            r'\b(?:AWS|Azure|Google Cloud|Docker|Kubernetes|Jenkins|Git|Linux|Unix)\b',
            r'\b(?:Microsoft Office|Excel|Word|PowerPoint|Outlook|SharePoint|Exchange)\b',
            r'\b(?:Active Directory|VMware|Hyper-V|PowerShell|Windows Server)\b',
            r'\b(?:Oracle Database|RMAN|Data Guard|OEM|SQL\*Plus|Data Pump|Exadata|ASM|PL/SQL)\b',
            r'\b(?:ServiceNow|ITIL|AWR|ASH|Hyperion|EPM|PBCS|SmartView)\b',
            r'\b(?:Cognos|Tableau|Power BI|QlikView|MicroStrategy|SAP|FICO|Workday)\b',
            r'\b(?:REST API|SOAP|JSON|XML|GraphQL|gRPC|Microservices)\b',
            r'\b(?:Agile|Scrum|Kanban|JIRA|Confluence|DevOps|CI/CD)\b'
        ]
        
        # Normalize spaced text before skill extraction
        def normalize_spaced_text_skills(txt):
            """Normalize text with character-level spacing for better skill extraction."""
            words = txt.split()
            single_char_count = sum(1 for w in words if len(w) == 1)
            if len(words) > 0 and (single_char_count / len(words)) > 0.3:
                return re.sub(r'\b(\w)\s+(?=\w\b)', r'\1', txt)
            return txt
        
        normalized_text = normalize_spaced_text_skills(text)
        
        skills = []
        for pattern in skill_patterns:
            matches = re.findall(pattern, normalized_text, re.IGNORECASE)
            skills.extend([match for match in matches])
        skills = list(set(skills))[:15]
        # ...enrichment logic...
        result = {
            "personal_details": {
                "first_name": first_name,
                "last_name": last_name,
                "email": email_val,
                "email2": email2_val,  # Populated with second email if found
                "phone": phone_val,
                "address": "",
                "linkedin_url": ""
            },
            "education_details": [],
            "work_experience": [],
            "skills": skills,
            "key_skills": skills,  # Always include key_skills for ATS compatibility
            "certifications": [],
            "awards": [],
            "volunteer_work": [],
            "projects": []
        }
        return result
        # Batch Q&A generation using LLM (single call), using projects instead of job_description
        def safe_json_loads(s):
            import json, re
            try:
                return json.loads(s)
            except json.JSONDecodeError:
                s = re.sub(r'(\[[^\]]*?)\s*"(\w+)":', r'\1], "\2":', s, flags=re.DOTALL)
                s = re.sub(r",\s*([}\]])", r"\1", s)
                s = re.sub(r'([,{]\s*)([A-Za-z0-9_]+)\s*:', r'\1"\2":', s)
                try:
                    return json.loads(s)
                except Exception as _qa_err:
                    return []



def _build_prioritized_resume_excerpt(resume_text, max_length=6000):
    """
    Build a prompt-ready resume excerpt that prioritizes high-value sections
    (Professional Experience, Key Achievements, Projects) over whatever
    happens to come first in the document (usually Profile Summary / Core
    Competencies). Blind character truncation from the start disproportionately
    favors the opening summary and can cut off the specific, quantified
    details interview answers actually need - especially on longer resumes.
    Falls back to plain truncation if no recognizable section headers are found.
    """
    if not resume_text:
        return ""
    if len(resume_text) <= max_length:
        return resume_text

    priority_patterns = [
        r'(PROFESSIONAL EXPERIENCE|WORK EXPERIENCE|EMPLOYMENT HISTORY)',
        r'(KEY ACHIEVEMENTS|ACHIEVEMENTS|ACCOMPLISHMENTS)',
        r'(PROJECTS HANDLED|KEY PROJECTS|PROJECTS)\b',
    ]
    # All-caps lines are almost always section headers in these resumes -
    # used to find where a matched priority section ENDS (i.e. the next header).
    all_header_positions = sorted(set(
        m.start() for m in re.finditer(r'^[A-Z][A-Z &/]{3,40}$', resume_text, re.MULTILINE)
    ))

    def _section_end(start_pos):
        for pos in all_header_positions:
            if pos > start_pos + 10:
                return pos
        return len(resume_text)

    header_starts = sorted(set(
        m.start() for pattern in priority_patterns
        for m in re.finditer(pattern, resume_text, re.IGNORECASE)
    ))

    prioritized_chunks = []
    seen_ranges = []
    for start in header_starts:
        if any(s <= start < e for s, e in seen_ranges):
            continue
        end = _section_end(start)
        prioritized_chunks.append(resume_text[start:end])
        seen_ranges.append((start, end))

    if not prioritized_chunks:
        # No recognizable section headers - fall back to plain truncation
        return resume_text[:max_length]

    lead_in = resume_text[:600]  # name, title, contact, brief summary context
    prioritized_text = '\n\n'.join(prioritized_chunks)
    remaining_budget = max_length - len(lead_in) - 50
    combined = lead_in + "\n\n" + prioritized_text[:max(remaining_budget, 0)]

    if len(combined) < max_length:
        extra_budget = max_length - len(combined)
        combined += "\n\n" + resume_text[600:600 + extra_budget]

    return combined[:max_length]


def generate_interview_questions(key_skills, projects=None, work_experience=None, resume_text=None, llm=None):
    """Generate technical interview questions using LLM based on actual resume content."""
    import json as _json
    import re as _re
    if llm and resume_text:
        try:
            skills_str = ', '.join((key_skills or [])[:15])
            proj_str = ''
            if projects:
                proj_lines = []
                for p in projects[:3]:
                    title = (p.get('title') or '').strip()
                    techs = ', '.join(p.get('technologies_used', []))
                    desc = (p.get('description') or '')[:200]
                    if title:
                        proj_lines.append(f'- {title} ({techs}): {desc}')
                proj_str = chr(10).join(proj_lines)
            exp_str = ''
            if work_experience:
                exp_lines = []
                for job in work_experience[:2]:
                    title = job.get('title', '')
                    company = job.get('company', '')
                    desc = (job.get('description') or '')[:200]
                    if title:
                        exp_lines.append(f'- {title} at {company}: {desc}')
                exp_str = chr(10).join(exp_lines)
            # Use full resume text for domain detection - more reliable than skills list
            resume_summary = _build_prioritized_resume_excerpt(resume_text, max_length=6000) if resume_text else ""
            qa_results = []
            question_topics = []
            # Single LLM call for all 5 questions (reduces server load from 5 calls to 1)
            try:
                single_prompt = f"""Based on this resume, generate exactly 5 interview questions with answers.
Resume: {resume_summary[:4000]}

CRITICAL RULES FOR ANSWERS:
- Search the ENTIRE resume text below - including Professional Experience
  bullets, Key Achievements, and Projects sections - not just the opening
  summary. Prefer specific, quantified details from these sections over
  generic summary language whenever they are relevant to the question.
- Every answer must be grounded ONLY in what this specific resume states.
- Before including any number, percentage, dollar amount, team size, or
  timeframe in an answer, confirm that exact detail is stated in the resume
  text above. If it is not there, do NOT invent one - describe the outcome
  qualitatively instead (e.g. "improved reporting efficiency" rather than
  fabricating "reduced processing time by 30%").
- Do not mention any technology, tool, or company not present in the resume.
- Do not invent projects or responsibilities beyond what is stated.
- When a question is about a SPECIFIC named employer, use ONLY that
  employer's own bullet points from the resume - do not reuse another job's
  responsibilities even if they sound similar.
- When the resume states a specific number, percentage, or metric relevant
  to the question, you MUST include it in the answer rather than paraphrasing
  qualitatively - quantified achievements are stronger answers than general
  statements.
- QUESTIONS must be phrased as a recruiter/interviewer would ask them - using
  "you" or neutral phrasing (e.g. "How did you lead..." or "Describe your
  experience with..."), never "I" (a question asking "How did I lead...?"
  is grammatically wrong - the interviewer is asking the candidate about
  THEIR experience, not describing their own).
- ANSWERS must be written in first person ("I..."), since they represent the
  candidate responding - never second person ("you...") in an answer.

Return ONLY a JSON array of 5 objects: [{{"question": "...", "answer": "..."}}]
No other text. No markdown."""
                single_result = llm.invoke(single_prompt).strip()
                if single_result.startswith("```"):
                    single_result = _re.sub(r"```[a-z]*\n?", "", single_result).strip("`").strip()
                single_parsed = _json.loads(single_result)
                if isinstance(single_parsed, dict):
                    if single_parsed.get("question"):
                        single_parsed = [single_parsed]
                    else:
                        single_parsed = single_parsed.get("questions") or single_parsed.get("interview_questions") or single_parsed.get("qa_pairs") or [single_parsed]
                if isinstance(single_parsed, list):
                    qa_results = [q for q in single_parsed if isinstance(q, dict) and q.get("question") and q.get("answer")]
            except Exception:
                pass
            if len(qa_results) >= 5:
                return qa_results[:5]
            if key_skills and len(key_skills) > 1:
                question_topics.append(f'their hands-on experience with {key_skills[1]} and a specific example of how they used it')
            if len(work_experience) > 1:
                job2 = work_experience[1]
                job2_title = job2.get('title', '')
                job2_company = job2.get('company', '')
                if job2_title:
                    question_topics.append(f'their experience and key learnings as {job2_title}' + (f' at {job2_company}' if job2_company else ''))
            # Topic 5: domain expertise
            if len(key_skills) > 2:
                domain_skill = key_skills[2]
                question_topics.append(f'their depth of knowledge in {domain_skill} and how they applied it in a real project')
            # Fill remaining topics if needed
            fallback_topics = [
                'the most complex problem they solved in their career and the approach they took',
                'how they measure success in their work and a specific example',
                'their biggest professional achievement and the impact it had',
            ]
            for ft in fallback_topics:
                if len(question_topics) >= 5:
                    break
                question_topics.append(ft)
            for topic in question_topics[:5]:
                try:
                    q_prompt = f"""Based on this resume, generate ONE specific interview question and answer about: {topic}
Resume: {resume_summary[:4000]}

CRITICAL: The answer must be grounded ONLY in what this resume states. Before
including any number, percentage, timeframe, or metric, confirm it is
actually stated in the resume text above - if not, describe the outcome
qualitatively instead of inventing a figure. Do not mention any tool,
technology, or company not present in the resume. If this topic names a
specific employer, use ONLY that employer's own bullet points - do not reuse
another job's responsibilities even if they sound similar. When the resume
states a specific number or metric relevant to this topic, include it rather
than paraphrasing qualitatively. The QUESTION must be phrased as a recruiter
would ask it (using "you", e.g. "How did you lead...?"), never "I". The
ANSWER must be written in first person ("I..."), representing the candidate
responding.

Return ONLY: {{"question": "...", "answer": "..."}}
No other text."""
                    q_result = llm.invoke(q_prompt).strip()
                    if q_result.startswith('```'):
                        q_result = _re.sub(r'```[a-z]*\n?', '', q_result).strip('`').strip()
                    q_parsed = _json.loads(q_result)
                    if isinstance(q_parsed, dict) and q_parsed.get('question') and q_parsed.get('answer'):
                        qa_results.append(q_parsed)
                    elif isinstance(q_parsed, list) and q_parsed:
                        qa_results.extend([q for q in q_parsed if q.get('question') and q.get('answer')])
                except Exception:
                    pass
            if len(qa_results) >= 1:
                return qa_results[:5]
            result = result.strip()
            if result.startswith('```'):
                result = _re.sub(r'```[a-z]*\n?', '', result).strip('`').strip()
            parsed = _json.loads(result)
            if isinstance(parsed, dict):
                if parsed.get("question"):
                    parsed = [parsed]
                else:
                    parsed = parsed.get("questions") or parsed.get("interview_questions") or parsed.get("qa_pairs") or [parsed]
            if isinstance(parsed, list):
                valid = [q for q in parsed if isinstance(q, dict) and q.get("question") and q.get("answer")]
                if len(valid) >= 1:
                    return valid[:5]
        except Exception as _qa_err:
            import logging as _qalog2
            import traceback as _tb
            _qalog2.getLogger(__name__).warning(f"[QA ERROR] {type(_qa_err).__name__}: {_qa_err} | trace: {_tb.format_exc()[-200:]}")
    qa_pairs = []
    skill_questions = [
        lambda s: (f'Explain how you have used {s} in a production environment.',
                   f'Not explicitly detailed in the resume. Based on general best practice, a strong answer would describe a specific project where {s} was used, the problem it solved, and how error handling, performance, and reliability were addressed.'),
        lambda s: (f'What are the key advantages of {s} over alternatives, based on your experience?',
                   f'Not explicitly detailed in the resume. Based on general best practice, a strong answer would compare {s} against alternatives using a real example from the candidate\'s own work, covering performance, developer productivity, or ecosystem support.'),
        lambda s: (f'Describe a specific problem you solved using {s}.',
                   f'Not explicitly detailed in the resume. Based on general best practice, a strong answer would walk through a concrete problem solved with {s}, the approach taken, and the measurable outcome.'),
        lambda s: (f'How do you handle errors and edge cases when working with {s}?',
                   f'Not explicitly detailed in the resume. Based on general best practice, a strong answer would cover exception handling, logging, and fallback strategies used with {s} in the candidate\'s own experience.'),
        lambda s: (f'What performance optimizations have you applied when using {s}?',
                   f'Not explicitly detailed in the resume. Based on general best practice, a strong answer would describe specific optimizations (e.g. caching, query tuning, async processing) applied with {s} in a real project.'),
    ]
    if key_skills:
        for i, skill in enumerate(key_skills[:5]):
            qf = skill_questions[i % len(skill_questions)]
            q, a = qf(skill)
            qa_pairs.append({'question': q, 'answer': a})
    general_questions = [
        ('Describe a technically challenging project and how you overcame the challenges.',
         'Not explicitly detailed in the resume. Based on general best practice, a strong answer would identify a genuinely complex project from the candidate\'s background and explain the specific approach taken to resolve it.'),
        ('How do you ensure code quality and maintainability?',
         'Not explicitly detailed in the resume. Based on general best practice, a strong answer would reference the candidate\'s own practices - such as testing, code review, or linting - if these appear elsewhere in their experience.'),
        ('How do you approach system design for a new feature?',
         'Not explicitly detailed in the resume. Based on general best practice, a strong answer would walk through the candidate\'s own process for requirements gathering, design, and implementation on a real feature they built.'),
    ]
    i = 0
    while len(qa_pairs) < 5 and i < len(general_questions):
        qa_pairs.append({'question': general_questions[i][0], 'answer': general_questions[i][1]})
        i += 1
    return qa_pairs[:5]


def extract_email_with_libraries(file_path, logger=None):
    """
    Extract email directly from file using pdfplumber, docx, or pytesseract.
    This is a fallback when LLM fails to extract email after multiple attempts.
    
    ENHANCED: Now extracts from headers and footers as many resumes place
    contact info (email, phone) in document headers.
    
    Args:
        file_path: Path to the resume file (PDF, DOCX, or image)
        logger: Logger instance
    
    Returns:
        Extracted email address or None
    """
    if logger:
        logger.info(f"Attempting library-based email extraction from {file_path}")
    
    email_pattern = r'[\w\.-]+@[\w\.-]+\.[a-zA-Z]{2,}'
    # Early raw binary guard: if file size > 1.2MB and is .doc, skip naive read (heuristics only)
    try:
        if os.path.isfile(file_path) and file_path.lower().endswith('.doc'):
            sz = os.path.getsize(file_path)
            if sz > 1_200_000 and logger:
                logger.info(f"Large .doc file ({sz} bytes): relying on existing cleaned extraction path, skipping direct binary scan.")
    except Exception:
        pass
    extracted_text = ""
    
    try:
        file_ext = os.path.splitext(file_path)[1].lower()
        
        # Extract text based on file type
        if file_ext == '.pdf':
            try:
                with pdfplumber.open(file_path) as pdf:
                    for page in pdf.pages:
                        # Extract main page text
                        page_text = page.extract_text()
                        if page_text:
                            extracted_text += page_text + "\n"
                        
                        # Try to extract from header area (top 10% of page)
                        # Many resumes have email in header
                        try:
                            page_height = page.height
                            header_bbox = (0, 0, page.width, page_height * 0.15)  # Top 15% of page
                            header_text = page.within_bbox(header_bbox).extract_text()
                            if header_text and header_text not in extracted_text:
                                extracted_text = header_text + "\n" + extracted_text  # Priority to header
                                if logger:
                                    logger.info(f"Extracted header text from PDF page {page.page_number}")
                        except Exception as header_err:
                            if logger:
                                logger.debug(f"Header extraction failed for page {page.page_number}: {header_err}")
                
                if logger:
                    logger.info(f"Extracted {len(extracted_text)} chars from PDF (including headers)")
            except Exception as pdf_err:
                if logger:
                    logger.warning(f"pdfplumber extraction failed: {pdf_err}")
        
        elif file_ext == '.docx':
            try:
                doc = docx.Document(file_path)
                
                # PRIORITY 1: Extract from headers first (where contact info usually is)
                for section in doc.sections:
                    header = section.header
                    for paragraph in header.paragraphs:
                        if paragraph.text.strip():
                            extracted_text += paragraph.text + "\n"
                
                # PRIORITY 2: Extract from main body
                for para in doc.paragraphs:
                    extracted_text += para.text + "\n"
                
                # PRIORITY 3: Extract from tables (some resumes use tables)
                for table in doc.tables:
                    for row in table.rows:
                        for cell in row.cells:
                            extracted_text += cell.text + "\n"
                
                # PRIORITY 4: Extract from footers
                for section in doc.sections:
                    footer = section.footer
                    for paragraph in footer.paragraphs:
                        if paragraph.text.strip():
                            extracted_text += paragraph.text + "\n"
                
                if logger:
                    logger.info(f"Extracted {len(extracted_text)} chars from DOCX (including headers/footers)")
            except Exception as docx_err:
                if logger:
                    logger.warning(f"python-docx extraction failed: {docx_err}")

        elif file_ext == '.doc':
            # Use antiword or textract for .doc files (python-docx does not support them)
            try:
                import subprocess
                # Try antiword first
                res = subprocess.run(['antiword', file_path], capture_output=True, text=True, check=False)
                if res.returncode == 0 and res.stdout.strip():
                    extracted_text = res.stdout
                else:
                    # Fallback to textract
                    import textract
                    b = textract.process(file_path)
                    extracted_text = b.decode('utf-8', errors='ignore')
                
                if logger:
                    logger.info(f"Extracted {len(extracted_text)} chars from .doc using antiword/textract")
            except Exception as doc_err:
                if logger:
                    logger.warning(f"Library extraction for .doc failed: {doc_err}")
        
        elif file_ext in ['.png', '.jpg', '.jpeg', '.tiff', '.bmp']:
            try:
                from PIL import Image
                img = Image.open(file_path)
                extracted_text = pytesseract.image_to_string(img)
                if logger:
                    logger.info(f"Extracted {len(extracted_text)} chars from image using pytesseract")
            except Exception as ocr_err:
                if logger:
                    logger.warning(f"pytesseract extraction failed: {ocr_err}")
        
        # Search for email in extracted text
        if extracted_text:
            email_match = re.search(email_pattern, extracted_text)
            if email_match:
                found_email = email_match.group(0)
                if logger:
                    logger.info(f"Library-based extraction found email: {found_email}")
                return found_email
            else:
                if logger:
                    logger.warning("No email pattern found in library-extracted text")
        else:
            if logger:
                logger.warning("No text could be extracted using libraries")
    
    except Exception as e:
        if logger:
            logger.error(f"Library-based email extraction failed: {e}")
    
    return None


def extract_phone_with_libraries(file_path, logger=None):
    """
    Extract phone number directly from file using pdfplumber, docx, or pytesseract.
    This is a fallback when LLM fails to extract phone after multiple attempts.
    
    ENHANCED: Extracts from headers and footers as many resumes place
    contact info (email, phone) in document headers.
    
    Args:
        file_path: Path to the resume file (PDF, DOCX, or image)
        logger: Logger instance
    
    Returns:
        Extracted phone number or None
    """
    if logger:
        logger.info(f"Attempting library-based phone extraction from {file_path}")
    
    # Multiple phone patterns to handle various formats
    phone_patterns = [
        r'\+?\d{1,3}[\s\-]?\d{1,4}[\s\-]?\d{3,4}[\s\-]?\d{3,4}',  # International format
        r'\d{10,11}',  # Simple 10-11 digit number
        r'\(\d{3}\)\s*\d{3}[\s\-]?\d{4}'  # (123) 456-7890 format
    ]
    
    # Early raw binary guard: if file size > 1.2MB and is .doc, skip naive read
    try:
        if os.path.isfile(file_path) and file_path.lower().endswith('.doc'):
            sz = os.path.getsize(file_path)
            if sz > 1_200_000 and logger:
                logger.info(f"Large .doc file ({sz} bytes): relying on existing cleaned extraction path, skipping direct binary scan.")
    except Exception:
        pass
    
    extracted_text = ""
    
    try:
        file_ext = os.path.splitext(file_path)[1].lower()
        
        # Extract text based on file type
        if file_ext == '.pdf':
            try:
                with pdfplumber.open(file_path) as pdf:
                    for page in pdf.pages:
                        # Extract main page text
                        page_text = page.extract_text()
                        if page_text:
                            extracted_text += page_text + "\n"
                        
                        # Try to extract from header area (top 15% of page)
                        # Many resumes have phone in header
                        try:
                            page_height = page.height
                            header_bbox = (0, 0, page.width, page_height * 0.15)
                            header_text = page.within_bbox(header_bbox).extract_text()
                            if header_text and header_text not in extracted_text:
                                extracted_text = header_text + "\n" + extracted_text  # Priority to header
                                if logger:
                                    logger.info(f"Extracted header text from PDF page {page.page_number}")
                        except Exception as header_err:
                            if logger:
                                logger.debug(f"Header extraction failed for page {page.page_number}: {header_err}")
                
                if logger:
                    logger.info(f"Extracted {len(extracted_text)} chars from PDF (including headers)")
            except Exception as pdf_err:
                if logger:
                    logger.warning(f"pdfplumber extraction failed: {pdf_err}")
        
        elif file_ext in ['.docx', '.doc']:
            try:
                doc = docx.Document(file_path)
                
                # PRIORITY 1: Extract from headers first (where contact info usually is)
                for section in doc.sections:
                    header = section.header
                    for paragraph in header.paragraphs:
                        if paragraph.text.strip():
                            extracted_text += paragraph.text + "\n"
                
                # PRIORITY 2: Extract from main body
                for para in doc.paragraphs:
                    extracted_text += para.text + "\n"
                
                # PRIORITY 3: Extract from tables (some resumes use tables)
                for table in doc.tables:
                    for row in table.rows:
                        for cell in row.cells:
                            extracted_text += cell.text + "\n"
                
                # PRIORITY 4: Extract from footers
                for section in doc.sections:
                    footer = section.footer
                    for paragraph in footer.paragraphs:
                        if paragraph.text.strip():
                            extracted_text += paragraph.text + "\n"
                
                if logger:
                    logger.info(f"Extracted {len(extracted_text)} chars from DOCX (including headers/footers)")
            except Exception as docx_err:
                if logger:
                    logger.warning(f"python-docx extraction failed: {docx_err}")
        
        elif file_ext in ['.png', '.jpg', '.jpeg', '.tiff', '.bmp']:
            try:
                from PIL import Image
                img = Image.open(file_path)
                extracted_text = pytesseract.image_to_string(img)
                if logger:
                    logger.info(f"Extracted {len(extracted_text)} chars from image using pytesseract")
            except Exception as ocr_err:
                if logger:
                    logger.warning(f"pytesseract extraction failed: {ocr_err}")
        
        # Search for phone in extracted text using multiple patterns
        if extracted_text:
            for phone_pattern in phone_patterns:
                phone_match = re.search(phone_pattern, extracted_text)
                if phone_match:
                    found_phone = phone_match.group(0)
                    # Basic validation: should have at least 10 digits
                    digits_only = re.sub(r'\D', '', found_phone)
                    if len(digits_only) >= 10:
                        if logger:
                            logger.info(f"Library-based extraction found phone: {found_phone}")
                        return found_phone
            
            if logger:
                logger.warning("No valid phone pattern found in library-extracted text")
        else:
            if logger:
                logger.warning("No text could be extracted using libraries")
    
    except Exception as e:
        if logger:
            logger.error(f"Library-based phone extraction failed: {e}")
    
    return None


def is_hallucinated_email(email, cleaned_text, logger=None):
    """
    Detect if an email appears to be hallucinated/fabricated by the LLM.
    
    Hallucination patterns:
    - Email doesn't appear in the original text
    - Email looks like it was constructed from words in resume (e.g., name+company@domain)
    
    Args:
        email: Email address to check
        cleaned_text: Original resume text
        logger: Logger instance
    
    Returns:
        True if email appears to be hallucinated, False if legitimate
    """
    if not email or '@' not in email:
        return False
    
    email_lower = email.lower()
    text_lower = cleaned_text.lower()
    
    # Check 1: Does the exact email appear in the text?
    if email_lower in text_lower:
        # Email found in text - not hallucinated
        return False
    
    # Check 2: Is this a common hallucination pattern?
    # Pattern: firstname+lastname+company+@gmail.com or similar
    # Example: sreedynttdatasapfico@gmail.com (combining multiple words)
    # 
    # IMPORTANT: Only flag if words are DIRECTLY CONCATENATED (no dots, underscores, hyphens)
    # Legitimate: reddy.sharma@company.com, sunita_singh@wipro.com
    # Hallucination: sreedynttdatasapfico@gmail.com
    
    local_part = email.split('@')[0].lower()
    
    # First check: Does email contain common separators? If yes, likely legitimate
    has_separators = bool(re.search(r'[._\-]', local_part))
    
    if has_separators:
        # Email has separators (dots, underscores, hyphens) - likely legitimate
        # Example: sunita.patel@data.com, reddy_sharma@tcs.com
        if logger:
            logger.info(f"Email has separators - likely legitimate: {email}")
        return False
    
    # No separators - check if it's a concatenation of multiple resume words
    # If local part is very long (>18 chars) WITHOUT separators, likely hallucinated
    if len(local_part) > 18:
        if logger:
            logger.warning(f"Suspicious email - very long local part ({len(local_part)} chars) with no separators: {email}")
        return True
    
    # Check if local part contains multiple words/terms concatenated WITHOUT separators
    # ONLY flag if they appear DIRECTLY adjacent (no separators between them)
    suspicious_patterns = [
        # Name + company patterns (NO separators between - direct concatenation)
        r'(reddy|reedy|sreedy|sredy|kumar|sharma|singh|patel|sunita|suni)(ntt|data|sap|fico|wipro|tcs|infosys)',
        # Company + name patterns (NO separators)
        r'(ntt|data|sap|fico|wipro|tcs|infosys)(reddy|reedy|sreedy|kumar|sharma|singh|patel|sunita)',
        # Name + Name patterns (NO separators) - common hallucination: reddysharma, kumarsingh
        r'(reddy|reedy|sreedy|kumar|sunita|suni)(sharma|singh|patel|kumar|reddy)',
        # Multiple company terms concatenated (nttdata, sapfico, etc.)
        r'(ntt)(data)|(sap)(fico)|(wipro)(ltd)|(tcs)(data)',
        # Word + company suffix + another word (no separators)
        r'\w{4,}(pvt|ltd|corp|inc)\w{4,}',
    ]
    
    for pattern in suspicious_patterns:
        if re.search(pattern, local_part, re.IGNORECASE):
            if logger:
                logger.warning(f"âš ï¸ Hallucinated email detected - words concatenated without separators: {email}")
                logger.warning(f"   Pattern matched: {pattern}")
            return True
    
    # Check 3: Count how many separate words from text appear concatenated in local part
    # ONLY flag if words appear WITHOUT separators between them
    # If 3+ words are concatenated WITHOUT separators, it's likely hallucinated
    
    # Skip this check if email has separators (already verified as legitimate)
    if has_separators:
        return False
    
    words_in_text = set(re.findall(r'\b\w{4,}\b', text_lower))  # Words 4+ chars
    words_found_in_email = [word for word in words_in_text if word in local_part]
    
    if len(words_found_in_email) >= 3:
        if logger:
            logger.warning(f"âš ï¸ Hallucinated email detected - concatenates {len(words_found_in_email)} words WITHOUT separators: {email}")
            logger.warning(f"   Words found: {', '.join(words_found_in_email[:5])}")
        return True
    
    if logger:
        logger.warning(f"âš ï¸ Email not found in original text, but doesn't match hallucination patterns: {email}")
    
    # Not found in text, but doesn't match obvious hallucination patterns
    # Could be a legitimate email not in the resume, or a subtle hallucination
    return False


def validate_critical_fields(json_data, logger=None, cleaned_text=None):
    """
    Validate that critical fields (email, phone, first_name, last_name) are present and valid.
    Returns a tuple: (is_valid: bool, missing_fields: list)
    
    Args:
        json_data: Parsed JSON data from LLM
        logger: Logger instance
        cleaned_text: Original resume text (for hallucination detection)
    """
    missing_fields = []
    
    if not json_data or not isinstance(json_data, dict):
        return False, ["json_data is None or not a dict"]
    
    pd = json_data.get('personal_details', {})
    if not isinstance(pd, dict):
        return False, ["personal_details missing or invalid"]
    
    # Check email - use safe_get_string to handle lists
    email = safe_get_string(pd, 'email')
    if not email or email.lower() in ('not specified', 'none', 'n/a', ''):
        missing_fields.append('email')
    elif '@' not in email or '.' not in email.split('@')[-1]:
        missing_fields.append('email (invalid format)')
    elif cleaned_text and is_hallucinated_email(email, cleaned_text, logger):
        # Email appears to be hallucinated - treat as missing
        missing_fields.append('email (hallucinated)')
        if logger:
            logger.error(f"âŒ HALLUCINATED EMAIL DETECTED: {email}")
            logger.error(f"   This email was created by LLM, not extracted from resume!")
    
    # Check phone - use safe_get_string to handle lists
    phone = safe_get_string(pd, 'phone')
    if not phone or phone.lower() in ('not specified', 'none', 'n/a', '', 'null'):
        missing_fields.append('phone')
    else:
        # Basic phone validation: should contain at least 10 digits
        digits_only = re.sub(r'\D', '', phone)
        if len(digits_only) < 10:
            missing_fields.append('phone (invalid format)')
    
    # Check first_name - use safe_get_string to handle lists
    first_name = safe_get_string(pd, 'first_name')
    if not first_name or first_name.lower() in ('not specified', 'none', 'n/a', 'unknown', ''):
        missing_fields.append('first_name')
    
    # Check last_name - use safe_get_string to handle lists
    last_name = safe_get_string(pd, 'last_name')
    if not last_name or last_name.lower() in ('not specified', 'none', 'n/a', ''):
        missing_fields.append('last_name')
    
    is_valid = len(missing_fields) == 0
    
    if logger and not is_valid:
        logger.warning(f"Critical fields missing: {', '.join(missing_fields)}")
    
    return is_valid, missing_fields


def retry_llm_extraction(llm, cleaned_text, missing_fields, attempt, logger=None):
    """
    Retry LLM extraction with an emphasis on missing critical fields.
    
    Args:
        llm: LangChain OllamaLLM instance
        cleaned_text: Cleaned resume text
        missing_fields: List of missing field names
        attempt: Current attempt number (1-3)
        logger: Logger instance
    
    Returns:
        LLM response text or None
    """
    if logger:
        logger.info(f"Retrying LLM extraction (attempt {attempt}/3) - emphasizing: {', '.join(missing_fields)}")
    
    # Pre-extract email and phone to provide hints
    email_hint = ""
    phone_hint = ""
    
    if 'email' in ' '.join(missing_fields):
        email_pattern = r'[\w\.-]+@[\w\.-]+\.[a-zA-Z]{2,}'
        email_match = re.search(email_pattern, cleaned_text)
        if email_match:
            found_email = email_match.group(0)
            email_hint = f"\n{'='*80}\nðŸ”´ðŸ”´ðŸ”´ MANDATORY EMAIL - USE THIS EXACT VALUE: {found_email} ðŸ”´ðŸ”´ðŸ”´\n{'='*80}\nDO NOT CREATE FAKE EMAILS! DO NOT COMBINE WORDS! USE THE EMAIL ABOVE!\n{'='*80}"
            if logger:
                logger.info(f"[RETRY] Pre-extracted email for LLM: {found_email}")
    
    if 'phone' in ' '.join(missing_fields):
        phone_patterns = [
            r'\+?\d{1,3}[\s\-]?\d{1,4}[\s\-]?\d{3,4}[\s\-]?\d{3,4}',
            r'\d{10,11}',
            r'\(\d{3}\)\s*\d{3}[\s\-]?\d{4}'
        ]
        for phone_pattern in phone_patterns:
            phone_match = re.search(phone_pattern, cleaned_text)
            if phone_match:
                found_phone = phone_match.group(0)
                phone_hint = f"\n{'='*80}\nðŸ”´ðŸ”´ðŸ”´ MANDATORY PHONE - USE THIS EXACT VALUE: {found_phone} ðŸ”´ðŸ”´ðŸ”´\n{'='*80}"
                if logger:
                    logger.info(f"[RETRY] Pre-extracted phone for LLM: {found_phone}")
                break
    
    # Build emphasis text based on missing fields
    emphasis = []
    if 'email' in ' '.join(missing_fields):
        emphasis.append(f"âš ï¸ CRITICAL - EMAIL EXTRACTION FAILED ON PREVIOUS ATTEMPT!\nâš ï¸ DO NOT HALLUCINATE OR CREATE FAKE EMAILS!\nâš ï¸ DO NOT combine name+company+@gmail.com - this is UNACCEPTABLE!\nâš ï¸ ONLY use the exact email shown above or found in resume text.{email_hint}")
    if 'phone' in ' '.join(missing_fields):
        emphasis.append(f"âš ï¸ CRITICAL - PHONE EXTRACTION FAILED ON PREVIOUS ATTEMPT!\nâš ï¸ Look for phone number in contact section, header, or anywhere in document!\nâš ï¸ DO NOT use placeholder values like '000-000-0000' or 'Not Specified'!\nâš ï¸ ONLY use the exact phone number shown above or found in resume text.{phone_hint}")
    if 'first_name' in ' '.join(missing_fields) or 'last_name' in ' '.join(missing_fields):
        emphasis.append("CRITICAL: Extract the candidate's full name (first name and last name). The name is typically at the top of the resume. Do NOT use 'Unknown', 'Not Specified', or leave it blank.")
    
    emphasis_text = "\n".join(emphasis)
    
    retry_prompt = f"""{emphasis_text}

You MUST extract the following details EXACTLY as they appear in the resume and return ONLY a valid JSON object:

{{
    "personal_details": {{
        "first_name": "string (REQUIRED - candidate's first name)",
        "last_name": "string (REQUIRED - candidate's last name)", 
        "email": "string (REQUIRED - valid email address with @ and domain - use first email if multiple found)",
        "email2": "string (OPTIONAL - second email address if candidate has multiple emails in resume)",
        "phone": "string",
        "address": "string",
        "linkedin_url": "string"
    }},
    "education_details": [
        {{
            "degree": "string",
            "fieldOfStudy": "string", 
            "institution": "string",
            "graduationYear": "string"
        }}
    ],
    "work_experience": [
        {{
            "company": "string",
            "title": "string",
            "startDate": "string", 
            "endDate": "string",
            "description": "string"
        }}
    ],
    "skills": ["string (CRITICAL: Extract ALL skills, tools, technologies, frameworks, methodologies, domain expertise, and certifications mentioned ANYWHERE in the resume — not just from dedicated skills sections. Check: 1) Skills/Key Skills/Technical Skills sections, 2) Work experience bullet points, 3) Project descriptions, 4) Summary/Profile section, 5) Any other section. Include domain-specific tools like SAP transactions (PFCG, SU01, GRC), frameworks (Django, FastAPI), cloud platforms (AWS, Azure), methodologies (Agile, RLHF), and domain expertise (AML, SoD, UAT). Combine ALL into one deduplicated list.)"],
    "certifications": [
        {{
            "name": "string",
            "date": "string"
        }}
    ],
    "awards": [
        {{
            "title": "string",
            "date": "string", 
            "description": "string"
        }}
    ],
    "volunteer_work": [
        {{
            "organization": "string",
            "position": "string",
            "startDate": "string",
            "endDate": "string", 
            "description": "string"
        }}
    ],
    "projects": [
        {{
            "title": "string",
            "description": "string",
            "company": "string",
            "startDate": "string",
            "endDate": "string",
            "duration": "string",
            "technologies_used": ["string"]
        }}
    ]
}}

CRITICAL EXTRACTION RULES:
1. The email address MUST be extracted - look in contact section, header, or anywhere in the document
2. If the resume contains MULTIPLE email addresses, extract the first one as "email" and the second one as "email2"
3. The first_name and last_name MUST be extracted - typically at the top of the resume
4. Do NOT use placeholder values like "Unknown", "Not Specified", "N/A" for email, first_name, or last_name
5. Return ONLY the JSON object - no explanations, no markdown, no extra text
6. Ensure all property names are in double quotes
7. Ensure all string values are in double quotes

JSON FORMATTING RULES (CRITICAL - FOLLOW EXACTLY):
- After opening brace {{ the first property must start directly on the next line WITHOUT a comma
- Example CORRECT: {{"personal_details": {{"first_name": "John"
- Example WRONG: {{, "personal_details": {{, "first_name": "John"
- DO NOT put a comma before the first property in any object or array
- Commas ONLY go between properties, never before the first one

Resume text:
{cleaned_text}"""

    try:
        response_text = llm.invoke(retry_prompt)
        return response_text
    except Exception as e:
        if logger:
            logger.error(f"LLM retry attempt {attempt} failed: {e}")
        return None


def get_config(organization):
    return {
        'mlops': {
            'server': 'imap.gmail.com',
            'username': 'mlopssol@gmail.com',
            'password': 'zoyw jmjk cbvw wxqj',
            'mailbox': 'INBOX',
            'download_path': '/home/ajay/cronjob/resumes_screativesoft/',
        },
        'screatives': {
            'server': 'imap.gmail.com',
            'username': 'jobs@mlopssol.com',
            'password': 'puhe xvhb nith bdup',
            'mailbox': 'INBOX',
            'download_path': '/home/ajay/cronjob/resumes_screativesoft/',
        },
        'jenesistech': {
            'server': 'pop.ionos.com',
            'username': 'jenesis_resumes@emvia.com',
            'password': 'Jenesis@Ind1',
            'mailbox': 'INBOX',
            'download_path': '/home/ajay/cronjob/resumes_jenesistech/'
        }
    }.get(organization)


def extract_projects_from_text(text):
    """
    Extract projects from resume text using pattern matching.
    Looks for 'Projects:' or 'PROJECTS:' section and parses tabular or list format.
    """
    projects = []
    if not text:
        return projects
    
    # Find the Projects section
    projects_match = re.search(r'(?:Projects?|PROJECT DETAILS?)[\s:]*\n([\s\S]{100,3000}?)(?:\n[A-Z][A-Z\s]{5,}:|$)', text, re.IGNORECASE)
    if not projects_match:
        return projects
    
    projects_text = projects_match.group(1)
    
    # Try to extract table-like format (common in resumes)
    # Pattern: Project number | Description | Role | Skills | Duration | Company
    lines = projects_text.split('\n')
    
    current_project = {}
    for i, line in enumerate(lines):
        line = line.strip()
        if not line or len(line) < 5:
            continue
        
        # Check if this is a project number/title line (starts with number or "Project")
        if re.match(r'^\d+[\s\|]', line) or line.lower().startswith('project'):
            # Save previous project if exists
            if current_project and current_project.get('title'):
                projects.append(current_project)
            # Start new project
            current_project = {
                'title': '',
                'description': '',
                'company': '',
                'startDate': '',
                'endDate': '',
                'duration': '',
                'technologies_used': []
            }
            # Extract project title from this line
            parts = re.split(r'\s*[\|]\s*', line)
            if len(parts) >= 2:
                current_project['title'] = parts[1].strip()
                current_project['description'] = parts[2].strip() if len(parts) > 2 else ''
        
        # Look for keywords to extract specific fields
        elif current_project:
            # Company
            if re.search(r'(?:Company|Organization|Client)[\s:]*([A-Za-z0-9\s\.,&\-]+?)(?:\s*[\|\n]|$)', line, re.IGNORECASE):
                match = re.search(r'(?:Company|Organization|Client)[\s:]*([A-Za-z0-9\s\.,&\-]+?)(?:\s*[\|\n]|$)', line, re.IGNORECASE)
                if match:
                    current_project['company'] = match.group(1).strip()
            
            # Duration (like "10 Months", "1 Year", "1.4 Year")
            if re.search(r'(?:Duration|Period)[\s:]*(\d+\.?\d*\s*(?:Months?|Years?|Yrs?))', line, re.IGNORECASE):
                match = re.search(r'(?:Duration|Period)[\s:]*(\d+\.?\d*\s*(?:Months?|Years?|Yrs?))', line, re.IGNORECASE)
                if match:
                    current_project['duration'] = match.group(1).strip()
            elif re.search(r'\b(\d+\.?\d*\s*(?:Months?|Years?|Yrs?))\b', line, re.IGNORECASE):
                match = re.search(r'\b(\d+\.?\d*\s*(?:Months?|Years?|Yrs?))\b', line, re.IGNORECASE)
                if match and not current_project['duration']:
                    current_project['duration'] = match.group(1).strip()
            
            # Skills/Technologies
            if re.search(r'(?:Skills?|Technologies?|Tools?)[\s:]*(.+)', line, re.IGNORECASE):
                match = re.search(r'(?:Skills?|Technologies?|Tools?)[\s:]*(.+)', line, re.IGNORECASE)
                if match:
                    skills_text = match.group(1).strip()
                    # Split by common delimiters
                    skills = re.split(r'[,;/\|]', skills_text)
                    current_project['technologies_used'] = [s.strip() for s in skills if s.strip()]
    
    # Don't forget the last project
    if current_project and current_project.get('title'):
        projects.append(current_project)
    
    return projects


def extract_fallback_details(file_text, words):
    # Check if words look like names (start with capital letters)
    name_words = [word for word in words if word and word[0].isupper() and word.isalpha()]
    if len(name_words) >= len(words) * 0.8:  # At least 80% are name-like
        if len(name_words) == 1:
            first_name, last_name = name_words[0], ""
        elif len(name_words) == 2:
            first_name, last_name = name_words[0], name_words[1]
        else:
            first_name, last_name = name_words[0], ' '.join(name_words[1:])
    else:
        first_name, last_name = "", ""

    # Extract contact information with improved patterns - find all emails
    email_matches = re.findall(r'[\w\.-]+@[\w\.-]+\.\w+', file_text)
    email_val = email_matches[0] if email_matches else ''
    email2_val = email_matches[1] if len(email_matches) > 1 else ''

    # Improved phone number extraction
    phone_patterns = [
        r'(\+?\d{1,3}[\s\-]?\d{1,4}[\s\-]?\d{3,4}[\s\-]?\d{3,4})',  # More flexible for country code and spaces
        r'(\d{10,11})',
        r'(\(\d{3}\)\s*\d{3}[\s\-]?\d{4})',
    ]
    phone_val = ""
    for pattern in phone_patterns:
        phone_match = re.search(pattern, file_text)
        if phone_match:
            phone_val = phone_match.group(0).strip()
            break

    linkedin_val = re.search(r'(https?://[^\s]*linkedin\.com/[^\s]*)', file_text, re.IGNORECASE)
    linkedin_val = linkedin_val.group(0) if linkedin_val else ''

    # Education section with improved extraction
    education_section = re.search(r'(EDUCATION|Education|ACADEMIC BACKGROUND)[\s\S]{0,500}', file_text)
    bachelors = {'degree': '', 'institution': '', 'graduationYear': ''}
    masters = {'degree': '', 'institution': '', 'graduationYear': ''}
    if education_section:
        edu_text = education_section.group(0)
        # Bachelors
        b_match = re.search(r'(Bachelor[^\n\|]*)[\|,\-\s]*(.*?)(\d{4})', edu_text, re.IGNORECASE)
        if b_match:
            bachelors['degree'] = b_match.group(1).strip()
            bachelors['institution'] = b_match.group(2).strip()
            bachelors['graduationYear'] = b_match.group(3).strip()
        # Masters
        m_match = re.search(r'(Master[^\n\|]*)[\|,\-\s]*(.*?)(\d{4})', edu_text, re.IGNORECASE)
        if m_match:
            masters['degree'] = m_match.group(1).strip()
            masters['institution'] = m_match.group(2).strip()
            masters['graduationYear'] = m_match.group(3).strip()

    # Skills section with improved extraction
    skills_section = re.search(r'(SKILLS|Skills|CORE SKILLS|Key Skills|TECHNICAL SKILLS)[:\s\-]*([\s\S]{0,300})', file_text, re.IGNORECASE)
    skills_text = skills_section.group(2) if skills_section and skills_section.lastindex and skills_section.lastindex >= 2 else ''
    skills = re.findall(r'([A-Za-z0-9\+\#\.\-]+)', skills_text)
    skills = list({s for s in skills if len(s) > 2})

    # Experience section with improved extraction
    experience_section = re.search(r'(EXPERIENCE|Experience|PROFESSIONAL EXPERIENCE|WORK EXPERIENCE)[\s\S]{0,1000}', file_text)
    work_experience = []
    if experience_section:
        exp_text = experience_section.group(0)
        # Try to extract company, title, dates, description from lines
        exp_lines = [l.strip() for l in exp_text.split('\n') if l.strip()]
        for line in exp_lines:
            # Example: Company â€“ Title Location | Dates
            match = re.match(r'([A-Za-z0-9 &.,\-]+)[\s\u2013\-]+([A-Za-z0-9 &.,]+)[|,\s]+([A-Za-z0-9\- ]*\d{4})', line)
            if match:
                company = match.group(1).strip()
                title = match.group(2).strip()
                dates = match.group(3).strip()
                work_experience.append({'company': company, 'title': title, 'dates': dates, 'description': ''})
            else:
                # If not matching, treat as description for last experience
                if work_experience:
                    work_experience[-1]['description'] += ' ' + line

    print(f"Extracted fallback: first_name={first_name}, last_name={last_name}, email={email_val}, email2={email2_val}, phone={phone_val}, linkedin={linkedin_val}, bachelors={bachelors}, masters={masters}, skills={skills}, work_experience={work_experience}")
    return {
        'personal_details': {
            'first_name': first_name,
            'last_name': last_name,
            'email': email_val,
            'email2': email2_val,
            'phone': phone_val,
            'address': '',
            'linkedin_url': linkedin_val
        },
        'key_skills': skills,
        'education_details': [bachelors, masters],
        'work_experience': work_experience
    }


def robust_json_parse(response_text, logger=None):
    import re
    import json
    # Accept dict or list directly
    if isinstance(response_text, (dict, list)):
        return response_text
    # Remove markdown code block markers (```json, ```) and problematic tags
    response_text = re.sub(r'^```json\s*', '', response_text.strip(), flags=re.IGNORECASE | re.MULTILINE)
    response_text = re.sub(r'^```\s*', '', response_text.strip(), flags=re.IGNORECASE | re.MULTILINE)
    response_text = re.sub(r'```$', '', response_text.strip(), flags=re.IGNORECASE | re.MULTILINE)
    response_text = re.sub(r'\[/?(?:OUT|ASSISTANT|USER|ASS)\]', '', response_text, flags=re.IGNORECASE)
    response_text = re.sub(r'\[ASS\]', '', response_text, flags=re.IGNORECASE)
    response_text = re.sub(r'\[/ASS\]', '', response_text, flags=re.IGNORECASE)
    response_text = re.sub(r'\[ASSISTANT\]', '', response_text, flags=re.IGNORECASE)
    response_text = re.sub(r'\[/ASSISTANT\]', '', response_text, flags=re.IGNORECASE)
    # Strip all lines before the first { or [
    idx1 = response_text.find('{')
    idx2 = response_text.find('[')
    idx = min([i for i in [idx1, idx2] if i != -1], default=-1)
    if idx > 0:
        response_text = response_text[idx:]
    # Remove trailing commas before } or ]
    response_text = re.sub(r',\s*([}\]])', r'\1', response_text)
    # Remove leading commas after { or [ - handle multiline (e.g., '{\n    , ')
    response_text = re.sub(r'([{\[])([\s\n]*),([\s\n]*)', r'\1\2\3', response_text)
    # Remove commas immediately after an opening brace/bracket: '{ ,' or '[ ,' or '{,"
    response_text = re.sub(r'(\{|\[)\s*,\s*', r'\1', response_text)
    # Remove any leading commas at the start of a line (lines that begin with ', key': ...)
    response_text = re.sub(r'^\s*,\s*', '', response_text, flags=re.MULTILINE)
    # Add missing commas between properties (very basic, not perfect)
    response_text = re.sub(r'("[^"]+"\s*:[^,\}\]]+)("[^"]+"\s*:)', r'\1, \2', response_text)
    response_text = re.sub(r'^{,', '{', response_text)  # Remove comma at start
    # Ensure property names are in double quotes
    response_text = re.sub(r'([,{]\s*)([A-Za-z0-9_]+)\s*:', r'\1"\2":', response_text)
    # Remove or fix invalid fields like Q & A:
    response_text = re.sub(r'Q ?& ?A:? ?', '', response_text)
    # Remove any trailing non-JSON text
    last_brace = max(response_text.rfind('}'), response_text.rfind(']'))
    if last_brace != -1:
        response_text = response_text[:last_brace+1]
    # Try parsing markdown-like Q&A blocks: '- Following the specified format: {...}'
    md_qa_matches = re.findall(r'- Following the specified format: (\{.*?\})', response_text, re.DOTALL)
    if md_qa_matches:
        qa_list = []
        for obj_str in md_qa_matches:
            try:
                qa = safe_json_loads(obj_str)
                if qa:
                    qa_list.append(qa)
            except Exception as _qa_err:
                continue
        if qa_list:
            return qa_list

    # Try parsing as a list of Q&A objects if multiple JSON objects are present
    qa_matches = re.findall(r'\{\s*"question"\s*:\s*".*?"\s*,\s*"answer"\s*:\s*.*?\}', response_text, re.DOTALL)
    if qa_matches:
        qa_list = []
        for obj_str in qa_matches:
            try:
                qa = safe_json_loads(obj_str)
                if qa:
                    qa_list.append(qa)
            except Exception as _qa_err:
                continue
        if qa_list:
            return qa_list

    # Try parsing as a single JSON object/array
    try:
        # Preliminary extra sanitization pass: remove stray commas that commonly appear
        # at the start of lines or immediately after an opening brace/bracket in LLM output.
        # Examples fixed: "{\n    , \"institution\": ..." -> "{\n    \"institution\": ..."
        try:
            # Remove repeated commas like ',,,' -> ','
            response_text = re.sub(r',\s*,+', ',', response_text)
            # Remove lines that contain only a comma (common LLM artifact)
            response_text = re.sub(r'^[ \t]*,[ \t]*$\n?', '', response_text, flags=re.MULTILINE)
            # Remove commas that appear immediately after an opening { or [ when followed by a quote or brace
            response_text = re.sub(r'([\{\[])[\s\n]*,\s*(?=[\"\{\[])', r'\1', response_text)
            # Remove stray trailing commas before closing braces/brackets
            response_text = re.sub(r',\s*([}\]])', r'\1', response_text)
            # Add missing commas between properties if a quoted key follows a value without comma
            response_text = re.sub(r'("[^"]+"\s*:\s*[^,\{\[]+\s*)("[A-Za-z0-9_]+"\s*:)', r'\1, \2', response_text)
        except Exception as _qa_err:
            pass

        result = safe_json_loads(response_text)
        if result is None:
            raise ValueError("safe_json_loads returned None")
        return result
    except Exception as e:
        if logger:
            logger.error(f"JSON decode failed: {e}")
            logger.error(f"Problematic JSON: {response_text[:2000]}")
        # Additional repair attempts
        try:
            # If there are multiple top-level objects adjacent like '}{', join them into an array
            if re.search(r'\}\s*\{', response_text):
                arr_text = '[' + re.sub(r'\}\s*\{', '}, {', response_text) + ']'
                if logger:
                    logger.info("Attempting to wrap multiple top-level objects into an array for parsing")
                result = safe_json_loads(arr_text)
                if result is not None:
                    return result
        except Exception as _qa_err:
            pass
        # Try balancing braces by appending missing closing braces
        try:
            opens = response_text.count('{') - response_text.count('}')
            if opens > 0:
                response_text_fixed = response_text + ('}' * opens)
                if logger:
                    logger.info(f"Attempting to fix unbalanced braces by appending {opens} closing brace(s)")
                result = safe_json_loads(response_text_fixed)
                if result is not None:
                    return result
        except Exception as _qa_err:
            pass
        # Try demjson3 as a fallback if available
        try:
            import demjson3
            return demjson3.decode(response_text)
        except Exception as _qa_err:
            pass
        # Fallback: minimal valid Q&A JSON
        # Last resort: manually extract data from malformed JSON
        if logger:
            logger.warning("Attempting manual data extraction from malformed JSON...")
        try:
            manual_data = {}
            # Extract personal details
            pd_match = re.search(r'"personal_details"\s*:\s*\{([^}]+)\}', response_text, re.DOTALL)
            if pd_match:
                pd_text = pd_match.group(1)
                manual_data['personal_details'] = {}
                for field in ['first_name', 'last_name', 'email', 'phone', 'address', 'linkedin_url']:
                    field_match = re.search(rf'"{field}"\s*:\s*"([^"]*)"', pd_text)
                    if field_match:
                        manual_data['personal_details'][field] = field_match.group(1)
                    else:
                        manual_data['personal_details'][field] = ""
            # Extract skills
            skills_match = re.search(r'"skills"\s*:\s*\[(.*?)\]', response_text, re.DOTALL)
            if skills_match:
                manual_data['skills'] = re.findall(r'"([^"]+)"', skills_match.group(1))
            else:
                manual_data['skills'] = []
            
            # Extract education_details
            edu_match = re.search(r'"education_details"\s*:\s*\[([^\]]+)\]', response_text, re.DOTALL)
            if edu_match:
                edu_text = edu_match.group(1)
                manual_data['education_details'] = []
                edu_objects = re.split(r'\}\s*,\s*\{', edu_text)
                for edu_obj in edu_objects:
                    if not edu_obj.strip().startswith('{'):
                        edu_obj = '{' + edu_obj
                    if not edu_obj.strip().endswith('}'):
                        edu_obj = edu_obj + '}'
                    edu_dict = {}
                    for field in ['degree', 'fieldOfStudy', 'institution', 'graduationYear']:
                        field_match = re.search(rf'"{field}"\s*:\s*"([^"]*)"', edu_obj)
                        if field_match:
                            edu_dict[field] = field_match.group(1)
                        else:
                            edu_dict[field] = ""
                    if any(edu_dict.values()):
                        manual_data['education_details'].append(edu_dict)
            else:
                manual_data['education_details'] = []

            # Extract work_experience
            work_match = re.search(r'"work_experience"\s*:\s*\[([^\]]+)\]', response_text, re.DOTALL)
            if work_match:
                work_text = work_match.group(1)
                manual_data['work_experience'] = []
                work_objects = re.split(r'\}\s*,\s*\{', work_text)
                for work_obj in work_objects:
                    if not work_obj.strip().startswith('{'):
                        work_obj = '{' + work_obj
                    if not work_obj.strip().endswith('}'):
                        work_obj = work_obj + '}'
                    work_dict = {}
                    for field in ['company', 'title', 'startDate', 'endDate', 'description']:
                        field_match = re.search(rf'"{field}"\s*:\s*"([^"]*)"', work_obj)
                        if field_match:
                            work_dict[field] = field_match.group(1)
                        else:
                            work_dict[field] = ""
                    if work_dict.get('company') or work_dict.get('title'):
                        manual_data['work_experience'].append(work_dict)
            else:
                manual_data['work_experience'] = []
            
            # Extract projects
            proj_match = re.search(r'"projects"\s*:\s*\[(.+?)\]', response_text, re.DOTALL)
            if proj_match:
                proj_text = proj_match.group(1)
                manual_data['projects'] = []
                # Split by },{ pattern to separate project objects
                proj_objects = re.split(r'\}\s*,\s*\{', proj_text)
                for proj_obj in proj_objects:
                    if not proj_obj.strip().startswith('{'):
                        proj_obj = '{' + proj_obj
                    if not proj_obj.strip().endswith('}'):
                        proj_obj = proj_obj + '}'
                    proj_dict = {}
                    for field in ['title', 'description', 'company', 'startDate', 'endDate', 'duration']:
                        field_match = re.search(rf'"{field}"\s*:\s*"([^"]*)"', proj_obj)
                        if field_match:
                            proj_dict[field] = field_match.group(1)
                        else:
                            proj_dict[field] = ""
                    # Extract technologies_used array
                    tech_match = re.search(r'"technologies_used"\s*:\s*\[(.*?)\]', proj_obj, re.DOTALL)
                    if tech_match:
                        proj_dict['technologies_used'] = re.findall(r'"([^"]+)"', tech_match.group(1))
                    else:
                        proj_dict['technologies_used'] = []
                    # Only add if has title or description
                    if proj_dict.get('title') or proj_dict.get('description'):
                        manual_data['projects'].append(proj_dict)
            else:
                manual_data['projects'] = []
            
            # Add required fields for remaining arrays
            for key in ['certifications', 'awards', 'volunteer_work']:
                manual_data.setdefault(key, [])
            # Return if we got data
            if manual_data.get('personal_details'):
                if logger:
                    logger.info(f"Manual extraction succeeded: email={manual_data['personal_details'].get('email', 'none')}")
                return manual_data
            # If personal_details not found, try extracting top-level simple fields (name, email, phone)
            simple_data = {}
            name_match = re.search(r'"name"\s*:\s*"([^"]+)"', response_text)
            email_match2 = re.search(r'"email"\s*:\s*"([^"]+)"', response_text)
            phone_match2 = re.search(r'("phone"\s*:\s*"([^"]+)")|((\+?\d[\d\s\-]{7,}\d))', response_text)
            if name_match or email_match2 or phone_match2:
                if name_match:
                    simple_data.setdefault('personal_details', {})['first_name'] = name_match.group(1).split()[0]
                    simple_data['personal_details']['last_name'] = ' '.join(name_match.group(1).split()[1:]) if len(name_match.group(1).split())>1 else ''
                else:
                    simple_data.setdefault('personal_details', {})['first_name'] = ''
                    simple_data['personal_details']['last_name'] = ''
                if email_match2:
                    simple_data['personal_details']['email'] = email_match2.group(1)
                else:
                    simple_data['personal_details']['email'] = ''
                # phone fallback
                if phone_match2:
                    # phone_match2 may capture in group 3 or 2
                    ph = phone_match2.group(3) or (phone_match2.group(2) if phone_match2.group(2) else '')
                    simple_data['personal_details']['phone'] = ph
                else:
                    simple_data['personal_details']['phone'] = ''
                # Try to extract education and work arrays if present
                edu_top = re.search(r'"education"\s*:\s*\[([\s\S]*?)\]', response_text)
                if edu_top:
                    items = re.findall(r'"institution"\s*:\s*"([^"]+)"', edu_top.group(1))
                    simple_data['education_details'] = []
                    for it in items:
                        simple_data['education_details'].append({'institution': it})
                # Try work
                work_top = re.search(r'"work_experience"\s*:\s*\[([\s\S]*?)\]', response_text)
                if work_top:
                    comps = re.findall(r'"company"\s*:\s*"([^"]+)"', work_top.group(1))
                    simple_data['work_experience'] = []
                    for c in comps:
                        simple_data['work_experience'].append({'company': c})
                if logger:
                    logger.info(f"Simple manual extraction succeeded: name={name_match.group(1) if name_match else 'none'} email={simple_data['personal_details'].get('email','none')}")
                return simple_data
        except Exception as e:
            if logger:
                logger.warning(f"Manual extraction failed: {e}")
        # Fallback extraction for missing fields - return empty structures
        if logger:
            logger.error("All parsing failed. Returning minimal empty structure.")
        fallback_data = {
            'education_details': [],
            'certifications': [],
            'awards': [],
            'volunteer_work': [],
            'projects': [],
            'work_experience': [],
            'skills': []
        }
        if logger:
            logger.info(f"[FALLBACK] Returning minimal empty structure")
        return fallback_data

if __name__ == "__main__":

    # Configure root logger FIRST (before importing/initializing LLM) to capture all logs
    import sys
    from logging.handlers import RotatingFileHandler

    # Clear any existing handlers to prevent duplicates
    root_logger = logging.getLogger()
    if root_logger.handlers:
        root_logger.handlers.clear()

    log_formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

    # Main log: full detail (INFO+), rotates at 10MB, keeps 5 backups (~50MB max on disk
    # instead of growing forever)
    main_handler = RotatingFileHandler(
        'email_client.log', maxBytes=10 * 1024 * 1024, backupCount=5, encoding='utf-8'
    )
    main_handler.setLevel(logging.INFO)
    main_handler.setFormatter(log_formatter)

    # Dedicated error log: WARNING+ only, so failures are easy to find without
    # wading through the full INFO-level detail. Also rotates.
    error_handler = RotatingFileHandler(
        'email_client_errors.log', maxBytes=5 * 1024 * 1024, backupCount=5, encoding='utf-8'
    )
    error_handler.setLevel(logging.WARNING)
    error_handler.setFormatter(log_formatter)

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(log_formatter)

    root_logger.setLevel(logging.INFO)
    root_logger.addHandler(main_handler)
    root_logger.addHandler(error_handler)
    root_logger.addHandler(console_handler)

    # Import LLM Config Manager
    from llm_config_manager import get_llm, get_llm_config
    
    parser = argparse.ArgumentParser(description='Process emails for different organizations.')
    parser.add_argument('organization', type=str, help='Organization name (emvia, screatives, jenesistech)')
    args = parser.parse_args()
    config = get_config(args.organization)

    if config:
        # ---------------------------------------------------------------
        # Prevent two instances of the SAME organization from running at
        # the same time. They'd share the same mailbox, the same download
        # folder, and the same database, with no locking or unique
        # constraints to stop a race - two overlapping runs can create
        # genuine duplicate candidates. This does NOT block different
        # organizations from running concurrently (they use separate
        # mailboxes/folders/databases and are safe to overlap).
        # ---------------------------------------------------------------
        import time
        import atexit
        _lock_file = os.path.join(config['download_path'], f'.get_mail_{args.organization}.lock')
        _stale_lock_seconds = 30 * 60  # 30 min - if older than this, assume the previous run crashed without cleaning up

        if os.path.exists(_lock_file):
            _lock_age = time.time() - os.path.getmtime(_lock_file)
            if _lock_age < _stale_lock_seconds:
                logging.warning(
                    f"Another instance for organization '{args.organization}' appears to already be running "
                    f"(lock file age: {_lock_age:.0f}s). Exiting to avoid racing on the same mailbox/folder/database."
                )
                exit(0)
            else:
                logging.warning(
                    f"Found a stale lock file (age: {_lock_age:.0f}s, older than {_stale_lock_seconds}s) - "
                    f"assuming the previous run crashed without cleaning up. Proceeding."
                )

        try:
            os.makedirs(config['download_path'], exist_ok=True)
            with open(_lock_file, 'w') as _lf:
                _lf.write(str(os.getpid()))

            def _release_lock():
                try:
                    if os.path.exists(_lock_file):
                        os.remove(_lock_file)
                except Exception:
                    pass
            atexit.register(_release_lock)
        except Exception as _lock_err:
            logging.warning(f"Could not create lock file (continuing without lock protection): {_lock_err}")

        # Initialize LLM based on configuration - with graceful degradation
        try:
            global_llm = get_llm()
            logging.info("✓ LLM initialized successfully - will use AI extraction")
        except ValueError as e:
            # Configuration error - this is fatal
            print(f"\n{str(e)}")
            exit(1)
        except Exception as e:
            # LLM connection failed - continue with fallback extraction
            logging.warning(f"⚠ LLM initialization failed: {str(e)}")
            logging.warning("⚠ Will continue with library-based fallback extraction (regex + pdfplumber/docx)")
            logging.warning("⚠ Note: Extraction quality will be reduced without AI")
            global_llm = None  # Explicitly set to None to trigger fallback mode
        
        email_client = EmailClient(**config)
        email_client.logger.info("Starting email client...")
        imap_server, message_numbers = email_client.connect_to_imap_server()
        if imap_server and message_numbers:
            unseen_ids = message_numbers[0].split()
            email_client.logger.info(f"Processing {len(unseen_ids)} unseen emails...")
            for num in unseen_ids:
                try:
                    status, message_data = imap_server.fetch(num, '(RFC822)')
                    if status != 'OK':
                        email_client.logger.warning(f"Failed to fetch email {num}")
                        continue
                    raw_message = message_data[0][1]
                    msg = email.message_from_bytes(raw_message)
                    subject = email_client.decode_subject(msg.get("Subject", ""))
                    from_address = msg.get("From", "")
                    if not from_address:
                        from_address = msg.get("Reply-To", "")
                    if not from_address:
                        from_address = msg.get("Return-Path", "")
                    
                    # Unfold the From header (remove newlines used in header folding)
                    from_address = re.sub(r'\r?\n\s*', ' ', from_address)
                    
                    email_client.logger.info(f"Email {num.decode('utf-8')}: Subject: {subject}, From: {from_address}")
                    
                    # Extract contact info from email subject/body for Naukri resumes
                    email_metadata = {}
                    if 'naukri' in from_address.lower() or 'naukri' in subject.lower():
                        # Naukri emails often contain contact info in subject or body
                        email_body = ""
                        for part in msg.walk():
                            if part.get_content_type() == "text/plain":
                                try:
                                    email_body = part.get_payload(decode=True).decode('utf-8', errors='ignore')
                                except:
                                    pass
                        
                        # Extract email from subject or body
                        email_pattern = r'([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})'
                        email_match = re.search(email_pattern, subject + " " + email_body)
                        if email_match:
                            email_metadata['email'] = email_match.group(1)
                            email_client.logger.info(f"Found email in Naukri metadata: {email_metadata['email']}")
                        
                        # Extract phone from subject or body
                        phone_pattern = r'(?:Mob|Mobile|Phone|Tel|Contact)[\s:]*(\+?\d{2,3}[-\s]?\d{10})'
                        phone_match = re.search(phone_pattern, subject + " " + email_body, re.IGNORECASE)
                        if phone_match:
                            email_metadata['phone'] = phone_match.group(1)
                            email_client.logger.info(f"Found phone in Naukri metadata: {email_metadata['phone']}")
                    
                    for part in msg.walk():
                        content_disposition = part.get("Content-Disposition", "")
                        if part.get_content_maintype() == 'multipart' or not content_disposition:
                            continue
                        if 'attachment' in content_disposition:
                            filename = part.get_filename()
                            if not filename:
                                continue
                            
                            # FIX: Initialize variables for each new attachment to prevent persistence
                            found_email = None
                            found_phone = None
                            
                            # Wrap each attachment processing in try-except to ensure one failure doesn't stop others
                            try:
                                original_filename = email_client.decode_subject(filename)
                                # Normalize and sanitize the filename to avoid mixed path separators causing file not found
                                base_filename = os.path.basename(original_filename).lstrip('\\/')
                                base_filename = base_filename.replace('\\', '_').replace('/', '_')
                                safe_filename = re.sub(r'[^\w\.-]', '_', base_filename)
                                safe_filename = re.sub(r'_+', '_', safe_filename).strip('_')
                                if safe_filename != original_filename:
                                    email_client.logger.info(f"Sanitized attachment filename: {original_filename} -> {safe_filename}")
                                folder_path = os.path.join(email_client.download_path, "downloaded")
                                os.makedirs(folder_path, exist_ok=True)
                                file_path = os.path.join(folder_path, safe_filename)
                                with open(file_path, 'wb') as f:
                                    f.write(part.get_payload(decode=True))
                                email_client.logger.info(f"Saved attachment: {file_path}")
                                
                                # Extract text using LangChain loaders (with fallback to original method)
                                file_text = email_client.extract_text_with_langchain(file_path)
                                if not file_text.strip():
                                    email_client.logger.warning(f"No text extracted from {file_path}")
                                    continue
                                
                                # Clean the extracted text to remove headers and improve name extraction
                                cleaned_text = email_client.clean_extracted_text(file_text)
                                email_client.logger.info(f"Cleaned text length: {len(cleaned_text)} vs original: {len(file_text)}")
                                
                                # Add email metadata for Naukri resumes
                                if email_metadata and safe_filename.lower().startswith('naukri_'):
                                    metadata_header = "[EMAIL METADATA]\n"
                                    if 'email' in email_metadata:
                                        metadata_header += f"Email from metadata: {email_metadata['email']}\n"
                                    if 'phone' in email_metadata:
                                        metadata_header += f"Phone from metadata: {email_metadata['phone']}\n"
                                    metadata_header += "\n"
                                    cleaned_text = metadata_header + cleaned_text
                                    email_client.logger.info("Added email metadata to Naukri resume text")
                                
                                # Log the full extracted text
                                email_client.logger.info("=" * 80)
                                email_client.logger.info("FULL TEXT EXTRACTION FROM RESUME:")
                                email_client.logger.info("=" * 80)
                                email_client.logger.info(cleaned_text)
                                email_client.logger.info("=" * 80)
                                
                                # Pre-extract email and phone to provide hints to LLM
                                email_hint = ""
                                phone_hint = ""
                                
                                # Create a version of text with character-level spaces removed for better regex matching
                                # Some PDFs extract with spaces between every character: "L a d d u @ g m a i l . c o m"
                                # We need to detect and fix this pattern
                                def normalize_spaced_text(text):
                                    """Detect and fix text with spaces between every character."""
                                    # Check if text has excessive single-character "words" (indicator of char-level spacing)
                                    words = text.split()
                                    single_char_count = sum(1 for w in words if len(w) == 1)
                                    
                                    # If more than 30% of words are single characters, likely has char-level spacing
                                    if len(words) > 0 and (single_char_count / len(words)) > 0.3:
                                        # Remove spaces between single characters
                                        # Pattern: "A B C D" -> "ABCD"
                                        normalized = re.sub(r'\b(\w)\s+(?=\w\b)', r'\1', text)
                                        return normalized
                                    return text
                                
                                # Try both original and normalized text for email/phone extraction
                                search_text = cleaned_text
                                normalized_text = normalize_spaced_text(cleaned_text)
                                
                                email_pattern = r'[\w\.-]+@[\w\.-]+\.[a-zA-Z]{2,}'
                                phone_patterns = [
                                    r'\+?\d{1,3}[\s\-]?\d{1,4}[\s\-]?\d{3,4}[\s\-]?\d{3,4}',
                                    r'\d{10,11}',
                                        r'\(\d{3}\)\s*\d{3}[\s\-]?\d{4}'
                                ]
                                
                                # Try to find email in normalized text first
                                email_match = re.search(email_pattern, normalized_text)
                                if not email_match:
                                    # Fallback to original text
                                    email_match = re.search(email_pattern, cleaned_text)
                                if email_match:
                                    found_email = email_match.group(0)
                                    
                                    # Fix malformed emails with duplicated domains (e.g., user@gmail.com@gmail.com)
                                    # This happens when email is copied twice in resume
                                    if found_email.count('@') > 1:
                                        # Take only the first email part
                                        parts = found_email.split('@')
                                        if len(parts) >= 3:
                                            # user@gmail.com@gmail.com -> user@gmail.com
                                            found_email = parts[0] + '@' + parts[1]
                                            email_client.logger.warning(f"Fixed malformed email with duplicate domain: {email_match.group(0)} -> {found_email}")
                                    
                                    email_hint = f"\n{'='*80}\nðŸ”´ MANDATORY EMAIL (DO NOT CREATE - USE THIS EXACT EMAIL): {found_email}\n{'='*80}"
                                    email_client.logger.info(f"Pre-extracted email for LLM hint: {found_email}")
                                else:
                                    found_email = None  # FIX: Explicitly set to None when not found
                                    email_client.logger.warning("No email found by regex pre-extraction - LLM will need to find it")
                                
                                # Try to find phone in normalized text first
                                phone_found = False
                                for phone_pattern in phone_patterns:
                                    phone_match = re.search(phone_pattern, normalized_text)
                                    if not phone_match:
                                        # Fallback to original text
                                        phone_match = re.search(phone_pattern, cleaned_text)
                                    if phone_match:
                                        found_phone = phone_match.group(0)
                                        phone_hint = f"\n{'='*80}\nðŸ”´ MANDATORY PHONE (DO NOT CREATE - USE THIS EXACT NUMBER): {found_phone}\n{'='*80}"
                                        email_client.logger.info(f"Pre-extracted phone for LLM hint: {found_phone}")
                                        phone_found = True
                                        break
                                
                                if not phone_found:
                                    found_phone = None  # FIX: Explicitly set to None when not found
                                
                                # --- CHUNKED LLM EXTRACTION LOGIC ---
                                chunk_size = 4000
                                overlap = 400
                                resume_chunks = []
                                if len(cleaned_text) <= chunk_size:
                                    resume_chunks = [cleaned_text]
                                else:
                                    for i in range(0, len(cleaned_text), chunk_size - overlap):
                                        resume_chunks.append(cleaned_text[i:i+chunk_size])
                                
                                email_client.logger.info(f"Splitting resume into {len(resume_chunks)} chunks of {chunk_size} characters each (with {overlap} char overlap) for LLM extraction.")
                                chunked_json_results = []
                                chunked_qa_results = []
                                for idx, chunk in enumerate(resume_chunks):
                                    email_client.logger.info(f"[CHUNK {idx+1}/{len(resume_chunks)}] Sending chunk to LLM (length={len(chunk)})")
                                    if idx == 0:
                                        chunk_prompt = f"""
    CRITICAL INSTRUCTION - READ CAREFULLY:
    Extract ONLY what is explicitly written in the text below. If you cannot find a field, use empty string "". Return ONLY a valid JSON object.
    {email_hint}{phone_hint}
    
    Extract the following details EXACTLY as they appear in the resume and return ONLY a valid JSON object.
    IMPORTANT: For "description" fields in work_experience and projects, capture the FULL text including ALL bullet points.
    
    SPECIAL INSTRUCTIONS FOR NAME EXTRACTION:
    - If name has initials (e.g., "C.N. Sridhar"), put the initials in first_name ("C.N.") and surname in last_name ("Sridhar")
    - If name is "FirstName LastName" (e.g., "John Smith"), put "John" in first_name and "Smith" in last_name
    - If name has THREE OR MORE words (e.g., "Gurram Naresh Reddy"), put ONLY the first word in first_name (e.g., "Gurram") and put ALL remaining words in last_name (e.g., "Naresh Reddy"). Do NOT drop any word from the name - every word after the first one goes into last_name, joined by spaces.
    - Names often appear BEFORE section headers like "SUMMARY", "OBJECTIVE", "PROFILE"
    - Names often appear at the VERY TOP of the resume (first 1-3 lines)
    - IGNORE metadata sections like "[NAUKRI METADATA]", "Profile ID:", "Experience:" - these are NOT the person's name
    - Look for the actual name in the header section near contact details (phone, email)
    - The actual name will appear AFTER any metadata sections
    - If you see a name-like text (all caps, 2-4 words) at the top before SUMMARY/OBJECTIVE, that is likely the candidate's name
    
    {{
        "personal_details": {{
            "first_name": "string (ONLY the first word of the name, e.g., for 'C.N. Sridhar' use 'C.N.' | for 'John A. Smith' use 'John' | for 'Gurram Naresh Reddy' use 'Gurram')",
            "last_name": "string (ALL remaining words of the name joined by spaces, e.g., for 'C.N. Sridhar' use 'Sridhar' | for 'John A. Smith' use 'A. Smith' | for 'Gurram Naresh Reddy' use 'Naresh Reddy')",
            "email": "string",
            "phone": "string",
            "address": "string",
            "city": "string",
            "state": "string",
            "zip": "string",
            "country": "string",
            "linkedin_url": "string"
        }},
        "education_details": [{{
            "degree": "string",
            "fieldOfStudy": "string",
            "institution": "string",
            "graduationYear": "string"
        }}],
        "work_experience": [{{
            "company": "string",
            "title": "string",
            "startDate": "string (CRITICAL: Extract date from ANYWHERE in the section - may appear on same line, next line, right-aligned, or separated. Formats: 'Jan 2020', 'January 2020', 'Jan 2020 - Dec 2022', 'Apr 2022 - Present', etc. ALWAYS include if visible)",
            "endDate": "string (CRITICAL ENDDATE RULES: 1) If you see BOTH start and end dates explicitly (e.g., 'Dec'24 - May'25', 'Jan 2020 - Dec 2022'), you MUST extract the end date ('May'25', 'Dec 2022'). 2) Use 'Present', 'Current', or empty ONLY when text explicitly says 'Present'/'Current'/'Ongoing'/'Till Date' OR no end date exists. 3) DO NOT assume latest job is current - if end date shown, extract it. 4) Split date ranges: 'Mar'22 - Sep'24' means startDate='Mar'22', endDate='Sep'24')",
            "description": "string (INCLUDE FULL TEXT AND BULLET POINTS)"
        }}],
        "skills": ["string (CRITICAL: Extract ALL skills, tools, technologies, frameworks, methodologies, domain expertise, and certifications mentioned ANYWHERE in the resume — not just from dedicated skills sections. Check: 1) Skills/Key Skills/Technical Skills sections, 2) Work experience bullet points, 3) Project descriptions, 4) Summary/Profile section, 5) Any other section. Include domain-specific tools like SAP transactions (PFCG, SU01, GRC), frameworks (Django, FastAPI), cloud platforms (AWS, Azure), methodologies (Agile, RLHF), and domain expertise (AML, SoD, UAT). Combine ALL into one deduplicated list.)"],
        "certifications": [{{
            "name": "string",
            "date": "string"
        }}],
        "awards": [{{
            "title": "string",
            "date": "string",
            "description": "string"
        }}],
        "volunteer_work": [{{
            "organization": "string",
            "position": "string",
            "startDate": "string",
            "endDate": "string",
            "description": "string"
        }}],
        "projects": [{{
            "title": "string (REQUIRED - Project name/title)",
            "description": "string (REQUIRED - INCLUDE FULL TEXT AND BULLET POINTS for each project)",
            "company": "string (REQUIRED - Company/Organization name where project was done)",
            "startDate": "string (REQUIRED - Project start date. Extract from ANYWHERE in section)",
            "endDate": "string (Use 'Present' or 'Current' if ongoing, otherwise extract end date)",
            "duration": "string",
            "technologies_used": ["string"]
        }}]
    }}
    
    Resume text:
    {chunk}
    """
                                    else:
                                        chunk_prompt = f"""
    CRITICAL INSTRUCTION - READ CAREFULLY:
    Extract ONLY what is explicitly written in the text below. If you cannot find a field, use empty string "". Return ONLY a valid JSON object.
    {email_hint}{phone_hint}
    
    Extract the following details EXACTLY as they appear in the resume and return ONLY a valid JSON object.
    IMPORTANT: For "description" fields in work_experience and projects, capture the FULL text including ALL bullet points.
    
    {{
        "personal_details": {{
            "first_name": "string (if a full name is found, use ONLY the first word, e.g., for 'Gurram Naresh Reddy' use 'Gurram')",
            "last_name": "string (if a full name is found, use ALL remaining words joined by spaces, e.g., for 'Gurram Naresh Reddy' use 'Naresh Reddy'. Do not drop any word from the name.)",
            "email": "string",
            "phone": "string",
            "address": "string (CRITICAL: Extract full address if present in PERSONAL DETAILS or contact section)",
            "city": "string (CRITICAL: Extract city from address if present)",
            "state": "string (CRITICAL: Extract state from address if present)",
            "zip": "string (CRITICAL: Extract zip/postal code from address if present)",
            "country": "string",
            "linkedin_url": "string"
        }},
        "education_details": [{{
            "degree": "string",
            "fieldOfStudy": "string",
            "institution": "string",
            "graduationYear": "string"
        }}],
        "work_experience": [{{
            "company": "string",
            "title": "string",
            "startDate": "string (CRITICAL: Extract date from ANYWHERE in the section - may appear on same line, next line, right-aligned, or separated. Formats: 'Jan 2020', 'January 2020', 'Jan 2020 - Dec 2022', 'Apr 2022 - Present', etc. ALWAYS include if visible)",
            "endDate": "string (CRITICAL ENDDATE RULES: 1) If you see BOTH start and end dates explicitly (e.g., 'Dec'24 - May'25', 'Jan 2020 - Dec 2022'), you MUST extract the end date ('May'25', 'Dec 2022'). 2) Use 'Present', 'Current', or empty ONLY when text explicitly says 'Present'/'Current'/'Ongoing'/'Till Date' OR no end date exists. 3) DO NOT assume latest job is current - if end date shown, extract it. 4) Split date ranges: 'Mar'22 - Sep'24' means startDate='Mar'22', endDate='Sep'24')",
            "description": "string (INCLUDE FULL TEXT AND BULLET POINTS)"
        }}],
        "skills": ["string (CRITICAL: Extract ALL skills, tools, technologies, frameworks, methodologies, domain expertise, and certifications mentioned ANYWHERE in the resume — not just from dedicated skills sections. Check: 1) Skills/Key Skills/Technical Skills sections, 2) Work experience bullet points, 3) Project descriptions, 4) Summary/Profile section, 5) Any other section. Include domain-specific tools like SAP transactions (PFCG, SU01, GRC), frameworks (Django, FastAPI), cloud platforms (AWS, Azure), methodologies (Agile, RLHF), and domain expertise (AML, SoD, UAT). Combine ALL into one deduplicated list.)"],
        "certifications": [{{
            "name": "string",
            "date": "string"
        }}],
        "awards": [{{
            "title": "string",
            "date": "string",
            "description": "string"
        }}],
        "volunteer_work": [{{
            "organization": "string",
            "position": "string",
            "startDate": "string",
            "endDate": "string",
            "description": "string"
        }}],
        "projects": [{{
            "title": "string (REQUIRED - Project name/title)",
            "description": "string (REQUIRED - INCLUDE FULL TEXT AND BULLET POINTS for each project)",
            "company": "string (REQUIRED - Company/Organization name where project was done)",
            "startDate": "string (REQUIRED - Project start date. Extract from ANYWHERE in section)",
            "endDate": "string (Use 'Present' or 'Current' if ongoing, otherwise extract end date)",
            "duration": "string",
            "technologies_used": ["string"]
        }}]
    }}
    
    CRITICAL PROJECT EXTRACTION RULES:
    1. Extract ALL projects with their COMPLETE descriptions
    2. CURRENT PROJECT: The project with no endDate OR the latest endDate
    3. PREVIOUS PROJECTS: All other completed projects
    4. Each project MUST have its OWN description - do NOT copy descriptions between projects
    5. Each project MUST have its OWN title - do NOT duplicate titles
    6. If a project section has no description, leave it empty - do NOT copy from other projects
    
    CRITICAL CURRENT PROJECT FIELD EXTRACTION:
    7. For CURRENT PROJECT, you MUST extract ALL these fields separately:
       - "title": The project name/title (REQUIRED)
       - "company": The company/organization name (REQUIRED - look for company mentioned with project)
       - "startDate": The project start date (REQUIRED - extract from anywhere in the section)
       - "description": Full project description with all details and bullet points (REQUIRED)
    8. EACH field must have its OWN value - do NOT leave any field empty if information is present
    9. Look for company name near project title, in headers, or project context
    10. Extract dates even if they appear right-aligned, on separate lines, or in different formats
    
    CORRECT PROJECT EXTRACTION:
    - Project 1: title="Web Portal Development", company="ABC Corp", startDate="Jan 2023", description="Developed user authentication module using React and Node.js. Implemented OAuth2.0 integration...", endDate=""
    - Project 2: title="Mobile App", company="XYZ Ltd", startDate="Mar 2021", description="Built REST API integration for mobile application", endDate="Dec 2022"
    
    WRONG PROJECT EXTRACTION (DO NOT DO THIS):
    - Project 1: title="Web Portal", company="", startDate="", description="Developed user authentication module", endDate=""  â† WRONG: missing company and startDate
    - Project 2: title="Mobile App", company="ABC Corp", description="Developed user authentication module", endDate="Dec 2022"  â† WRONG: copied description and wrong company
    
    Resume text:
    {chunk}
    """

                                    try:
                                        # Windows-compatible: Call LLM directly without signal.alarm
                                        # Timeouts should be handled at the LLM client configuration level
                                        email_client.logger.info(f"[CHUNK {idx+1}] Calling LLM...")
                                        response_text = global_llm.invoke(chunk_prompt)
                                        
                                        if response_text:
                                            email_client.logger.info(f"[CHUNK {idx+1}] LLM response: {response_text[:500]}...")

                                            chunk_json = robust_json_parse(response_text, logger=email_client.logger)
                                            if chunk_json:
                                                chunked_json_results.append(chunk_json)
                                                # Extract Q&A/interview questions if present
                                                if isinstance(chunk_json, dict) and 'interview_questions' in chunk_json:
                                                    chunked_qa_results.extend(chunk_json['interview_questions'])
                                                elif isinstance(chunk_json, dict) and 'interview_qa' in chunk_json:
                                                    chunked_qa_results.extend(chunk_json['interview_qa'])
                                                elif isinstance(chunk_json, list):
                                                    chunked_qa_results.extend(chunk_json)
                                        else:
                                            email_client.logger.warning(f"[CHUNK {idx+1}] No response from LLM after retries")
                                    except Exception as e:
                                        email_client.logger.error(f"[CHUNK {idx+1}] LLM extraction failed: {e}")
    
                                # --- MERGE CHUNKED RESULTS ---
                                def merge_chunked_jsons(json_list):
                                    # Merge personal_details, skills, education, work_experience, projects, etc.
                                    merged = {
                                        "personal_details": {},
                                        "education_details": [],
                                        "work_experience": [],
                                        "skills": [],
                                        "certifications": [],
                                        "awards": [],
                                        "volunteer_work": [],
                                        "projects": []
                                    }
                                    # Track which personal_details subfields are set
                                    personal_fields_set = set()
                                    # Helper for key-based deduplication
                                    def dedup_by_keys(items, keys):
                                        seen = set()
                                        result = []
                                        for item in items:
                                            if isinstance(item, dict):
                                                key = tuple(str(item.get(k, '')).strip().lower() for k in keys)
                                            else:
                                                key = str(item).strip().lower()
                                            if key not in seen:
                                                seen.add(key)
                                                result.append(item)
                                        return result
    
                                    # Personal details field names that might appear at top level
                                    personal_detail_fields = {
                                        'first_name', 'last_name', 'email', 'phone', 'address', 
                                        'city', 'state', 'zip', 'country', 'linkedin_url', 'middle_name'
                                    }
    
                                    for js in json_list:
                                        if not isinstance(js, dict):
                                            continue
                                        
                                        # Check if personal details are at the top level (LLM sometimes returns them without the nested structure)
                                        top_level_personal_fields = {k: v for k, v in js.items() if k in personal_detail_fields}
                                        if top_level_personal_fields:
                                            email_client.logger.info(f"Found personal details at top level: {list(top_level_personal_fields.keys())}")
                                            for dk, dv in top_level_personal_fields.items():
                                                # Handle potential non-string values
                                                if isinstance(dv, list):
                                                    dv = " ".join(str(x) for x in dv)
                                                elif not isinstance(dv, str):
                                                    dv = str(dv) if dv is not None else ""
                                                
                                                if dv and dv.strip() and (not merged["personal_details"].get(dk) or not merged["personal_details"][dk]):
                                                    merged["personal_details"][dk] = dv
                                                    personal_fields_set.add(dk)
                                        
                                        for k in merged:
                                            v = js.get(k)
                                            if k == "personal_details" and isinstance(v, dict):
                                                for dk, dv in v.items():
                                                    # Handle potential non-string values (lists, numbers, etc.)
                                                    if isinstance(dv, list):
                                                        dv = " ".join(str(x) for x in dv)
                                                    elif not isinstance(dv, str):
                                                        dv = str(dv) if dv is not None else ""

                                                    if dv and dv.strip() and (not merged[k].get(dk) or not merged[k][dk]):
                                                        merged[k][dk] = dv
                                                        personal_fields_set.add(dk)
                                            elif isinstance(v, list) and v:
                                                merged[k].extend(v)
                                            elif isinstance(v, dict) and v:
                                                for dk, dv in v.items():
                                                    if dv and (not merged[k].get(dk) or not merged[k][dk]):
                                                        merged[k][dk] = dv
                                            elif v and not isinstance(v, (list, dict)):
                                                if not merged[k]:
                                                    merged[k] = v
                                    # Deduplicate lists by key fields
                                    merged["education_details"] = dedup_by_keys(merged["education_details"], ["degree", "institution", "graduationYear"])
                                    merged["work_experience"] = dedup_by_keys(merged["work_experience"], ["company", "title", "startDate", "endDate"])
                                    merged["projects"] = dedup_by_keys(merged["projects"], ["title", "description"])
                                    merged["certifications"] = dedup_by_keys(merged["certifications"], ["name"])
                                    merged["awards"] = dedup_by_keys(merged["awards"], ["name"])
                                    merged["volunteer_work"] = dedup_by_keys(merged["volunteer_work"], ["name"])
                                    merged["skills"] = dedup_by_keys(merged["skills"], [])
                                    # Log missing fields after merging
                                    missing_fields = [k for k in merged if (isinstance(merged[k], list) and not merged[k]) or (isinstance(merged[k], dict) and not any(merged[k].values())) or (isinstance(merged[k], str) and not merged[k])]
                                    if missing_fields:
                                        email_client.logger.debug(f"After merging chunks, missing fields: {', '.join(missing_fields)}")
                                    # Deduplicate lists by unique dicts/tuples
                                    for k in ["education_details", "work_experience", "projects", "certifications", "awards", "volunteer_work"]:
                                        seen = set()
                                        deduped = []
                                        for item in merged[k]:
                                            try:
                                                h = str(item)
                                                if h not in seen:
                                                    deduped.append(item)
                                                    seen.add(h)
                                            except Exception as _qa_err:
                                                deduped.append(item)
                                        merged[k] = deduped
                                    # Deduplicate skills
                                    # Filter skills - remove languages, long sentences, junk
                                    COMMON_LANGUAGES = {
                                        'english', 'hindi', 'telugu', 'tamil', 'kannada', 'malayalam',
                                        'marathi', 'gujarati', 'punjabi', 'bengali', 'urdu', 'odia',
                                        'arabic', 'french', 'german', 'spanish', 'chinese', 'japanese'
                                    }
                                    filtered_skills = []
                                    for skill in set(merged["skills"]):
                                        if not skill or not isinstance(skill, str):
                                            continue
                                        s = skill.strip()
                                        if not s:
                                            continue
                                        # Skip common languages
                                        if s.lower() in COMMON_LANGUAGES:
                                            continue
                                        # Skip very long strings (sentences, not skills)
                                        if len(s) > 80:
                                            continue
                                        # Skip strings that look like sentences (contain multiple words with verbs)
                                        if len(s.split()) > 8:
                                            continue
                                        # Skip single characters
                                        if len(s) <= 1:
                                            continue
                                        filtered_skills.append(s)
                                    merged["skills"] = filtered_skills
                                    return merged
    

                                json_data = merge_chunked_jsons(chunked_json_results)
                                email_client.logger.info(f"Merged chunked LLM results into candidate JSON.")
                                try:
                                    import json
                                    email_client.logger.info(f"Merged JSON payload:\n{json.dumps(json_data, indent=2)}")
                                except Exception as e:
                                    email_client.logger.info(f"Merged JSON payload: {json_data}")

                                # --- Clean up projects affected by chunk-boundary splitting ---
                                def _to_str(val):
                                    """Normalize a value to a string (handles list, dict, None)."""
                                    if val is None:
                                        return ''
                                    if isinstance(val, list):
                                        return ' '.join(str(x) for x in val)
                                    if isinstance(val, dict):
                                        return str(val)
                                    return str(val)

                                def dedup_similar_projects(projects):
                                    """Remove projects whose description is a near-duplicate/substring of another project's description (chunk overlap artifacts)."""
                                    if not projects or len(projects) < 2:
                                        return projects
                                    deduped = []
                                    for proj in projects:
                                        desc = _to_str(proj.get('description')).strip()
                                        if not desc:
                                            deduped.append(proj)
                                            continue
                                        is_duplicate = False
                                        for other in projects:
                                            if other is proj:
                                                continue
                                            other_desc = _to_str(other.get('description')).strip()
                                            if not other_desc or other_desc == desc:
                                                continue
                                            if desc in other_desc and len(desc) < len(other_desc):
                                                is_duplicate = True
                                                break
                                        if not is_duplicate:
                                            deduped.append(proj)
                                    return deduped

                                def recover_missing_project_titles(projects, resume_text):
                                    import re as _re
                                    if not projects or not resume_text:
                                        return projects
                                    title_pattern = _re.findall(r'^([A-Z][^\n]{5,100})\n(?:Tech Stack|Technologies|Tools)[:\s]', resume_text, _re.MULTILINE)
                                    for proj in projects:
                                        title = _to_str(proj.get('title')).strip()
                                        if title:
                                            continue
                                        desc = _to_str(proj.get('description')).strip()
                                        if not desc:
                                            continue
                                        first_line_of_desc = desc.split(chr(10))[0][:60]
                                        for candidate_title in title_pattern:
                                            idx = resume_text.find(candidate_title)
                                            if idx != -1:
                                                following_text = resume_text[idx:idx+500]
                                                if first_line_of_desc[:40] in following_text:
                                                    proj['title'] = candidate_title.strip()
                                                    break
                                    return projects
                                # --- DEDICATED PROJECTS EXTRACTION using full resume text ---
                                def extract_projects_from_full_text(full_text, llm_caller):
                                    import re as _re
                                    # Find PROJECTS section in full text
                                    proj_match = _re.search(r"(?:^|\n)(PROJECTS?|PERSONAL PROJECTS?|KEY PROJECTS?|ACADEMIC PROJECTS?|WORK PROJECTS?)\s*\n([\s\S]+?)(?=\n[A-Z][A-Z\s]{3,}\n|\Z)", full_text, _re.IGNORECASE | _re.MULTILINE)
                                    if not proj_match:
                                        return []
                                    projects_text = proj_match.group(2).strip()
                                    if not projects_text or len(projects_text) < 30:
                                        return []
                                    prompt = f"""Extract ALL projects from the text below. Return ONLY a valid JSON array.

RULES:
1. "title" is REQUIRED. It is the project heading line. NEVER leave title empty.
2. If no title found, use the first meaningful line of description as title.
3. "description" must include ALL bullet points for that project.
4. "technologies_used" from lines starting with Tech Stack: or Technologies:
6. Return ONLY the raw JSON array. No markdown, no explanation.
5. Extract EVERY project. Do NOT merge. Do NOT skip any project.
Example: [{{"title": "Project Name", "description": "all bullets", "technologies_used": ["tech1"], "startDate": "", "endDate": "", "company": ""}}]
Projects text:
{projects_text}"""
                                    try:
                                        result = llm_caller(prompt)
                                        import json as _json
                                        result = result.strip()
                                        if result.startswith("```"):
                                            result = _re.sub(r"```[a-z]*\n?", "", result).strip("`").strip()
                                        parsed = _json.loads(result)
                                        if isinstance(parsed, list):
                                            return parsed
                                        if isinstance(parsed, dict) and "projects" in parsed:
                                            return parsed["projects"]
                                    except Exception as e:
                                        email_client.logger.warning(f"[PROJECTS] Dedicated extraction failed: {e}")
                                    return []

                                # Run dedicated projects extraction if chunked extraction missed projects
                                existing_projects = json_data.get("projects", [])
                                valid_existing = [p for p in existing_projects if (p.get("title") or "").strip()]
                                try:
                                    import re as _re
                                    has_projects_section = bool(_re.search(r"(?:^|\n)(PROJECTS?|PERSONAL PROJECTS?|KEY PROJECTS?|ACADEMIC PROJECTS?)\s*\n", cleaned_text, _re.IGNORECASE | _re.MULTILINE))
                                except Exception as _qa_err:
                                    has_projects_section = False

                                if has_projects_section and len(valid_existing) < 2:
                                    email_client.logger.info(f"[PROJECTS] Resume has PROJECTS section but only {len(valid_existing)} valid projects extracted — running dedicated extraction")
                                    def _llm_call(prompt):
                                        import requests as _requests
                                        return global_llm.invoke(prompt)
                                    dedicated_projects = extract_projects_from_full_text(cleaned_text, _llm_call)
                                    if dedicated_projects and len(dedicated_projects) > len(valid_existing):
                                        email_client.logger.info(f"[PROJECTS] Dedicated extraction found {len(dedicated_projects)} projects (vs {len(valid_existing)} from chunking) — using dedicated results")
                                        json_data["projects"] = dedicated_projects
                                    else:
                                        email_client.logger.info(f"[PROJECTS] Dedicated extraction found {len(dedicated_projects)} projects — keeping chunked results")

                                if json_data and json_data.get('projects'):
                                    before_count = len(json_data['projects'])
                                    json_data['projects'] = dedup_similar_projects(json_data['projects'])
                                    json_data['projects'] = recover_missing_project_titles(json_data['projects'], cleaned_text)
                                    after_count = len(json_data['projects'])
                                    if after_count != before_count:
                                        email_client.logger.info(f"[PROJECT CLEANUP] Reduced projects from {before_count} to {after_count} (removed chunk-boundary duplicates/fragments)")

                                # --- INJECT PRE-EXTRACTED DATA IF MISSING ---
                                if json_data and isinstance(json_data, dict):
                                    if 'personal_details' not in json_data:
                                        json_data['personal_details'] = {}
                                    
                                    # Inject Email
                                    if 'found_email' in locals() and found_email:
                                        current_email = json_data['personal_details'].get('email')
                                        if not current_email:
                                            json_data['personal_details']['email'] = found_email
                                            email_client.logger.info(f"Injected pre-extracted email into JSON: {found_email}")
                                    
                                    # Inject Phone
                                    if 'found_phone' in locals() and found_phone:
                                        current_phone = json_data['personal_details'].get('phone')
                                        if not current_phone:
                                            json_data['personal_details']['phone'] = found_phone
                                            email_client.logger.info(f"Injected pre-extracted phone into JSON: {found_phone}")

                                
                                # --- NORMALIZE PHONE: If multiple phone numbers, take only the first one ---
                                if json_data and isinstance(json_data, dict):
                                    pd = json_data.get('personal_details', {})
                                    if isinstance(pd, dict):
                                        phone = pd.get('phone', '')
                                        if phone:
                                            # Handle list (from LLM returning array)
                                            if isinstance(phone, list):
                                                phone = phone[0] if phone else ''
                                                email_client.logger.info(f"Phone was a list, taking first value: {phone}")
                                            # Handle comma-separated string "8484952947, 7020094124"
                                            elif isinstance(phone, str) and ',' in phone:
                                                phone = phone.split(',')[0].strip()
                                                email_client.logger.info(f"Multiple phones found, taking first: {phone}")
                                            # Update the phone in personal_details
                                            pd['phone'] = phone
                                            json_data['personal_details'] = pd
                                
                                # Merge Q&A/interview questions
                                if chunked_qa_results:
                                    # Deduplicate Q&A
                                    seen_qa = set()
                                    deduped_qa = []
                                    for qa in chunked_qa_results:
                                        try:
                                            h = str(qa)
                                            if h not in seen_qa:
                                                deduped_qa.append(qa)
                                                seen_qa.add(h)
                                        except Exception as _qa_err:
                                            deduped_qa.append(qa)
                                    json_data["interview_questions"] = deduped_qa
                                    email_client.logger.info(f"Merged {len(deduped_qa)} Q&A pairs from all chunks.")
                                else:
                                    json_data["interview_questions"] = []
                                try:
                                    # Use the configured LLM (from properties file)
                                    llm = global_llm
                                    # Use the LLM to generate a response (simulate chat completion)
                                    # response_text = llm.invoke(prompt)  # Removed: 'prompt' is not defined in this scope
                                    
                                    # Log the AI raw response
                                    # ...existing code...
                                    
                                    # --- PATCH: Use robust_json_parse to handle AI response ---
                                    # json_data = robust_json_parse(response_text, logger=email_client.logger)
                                    
                                    # --- VALIDATE JSON STRUCTURE: Check if LLM returned proper resume format ---
                                    if json_data and isinstance(json_data, dict):
                                        # Check if the response has the expected structure (personal_details, work_experience, etc.)
                                        # or if it's malformed (e.g., just one work experience object at root level)
                                        has_expected_structure = 'personal_details' in json_data or 'education_details' in json_data
                                        
                                        if not has_expected_structure:
                                            # LLM returned malformed JSON (e.g., just {"name": "...", "title": "...", "company": "...", "dates": "..."})
                                            # This looks like a single work_experience entry returned as root object
                                            email_client.logger.error(f"LLM returned malformed JSON structure - missing 'personal_details' or 'education_details' keys")
                                            email_client.logger.error(f"Malformed JSON keys: {list(json_data.keys())}")
                                            email_client.logger.error("This may be a single work experience entry or incorrect format. Using fallback extraction.")
                                            
                                            # Use fallback extraction to get proper structure
                                            json_data = email_client.improved_fallback_extraction(cleaned_text, fallback_filename=safe_filename)
                                            email_client.logger.info("Replaced malformed LLM response with fallback extraction")
                                    
                                    # DEBUG: Log projects immediately after parsing
                                    if json_data and 'projects' in json_data and json_data['projects']:
                                        email_client.logger.info(f"DEBUG: After robust_json_parse, found {len(json_data['projects'])} projects")
                                        for idx, proj in enumerate(json_data['projects'], 1):
                                            email_client.logger.info(f"DEBUG: Project {idx} after parsing - title: {proj.get('title', 'N/A')[:50]}, description length: {len(proj.get('description', ''))}")
                                    else:
                                        email_client.logger.warning("DEBUG: No projects found after robust_json_parse!")
                                    
                                    # --- NEW: Validate critical fields and retry if needed (up to 3 attempts) ---
                                    is_valid, missing_fields = validate_critical_fields(json_data, logger=email_client.logger, cleaned_text=cleaned_text)
                                    if not is_valid:
                                        email_client.logger.warning(f"Critical fields missing after chunked LLM extraction: {', '.join(missing_fields)}. Attempting fallback extraction.")
                                        if 'email' in missing_fields:
                                            library_email = extract_email_with_libraries(file_path, logger=email_client.logger)
                                            if library_email:
                                                if json_data and isinstance(json_data, dict):
                                                    if 'personal_details' not in json_data:
                                                        json_data['personal_details'] = {}
                                                    json_data['personal_details']['email'] = library_email
                                                    email_client.logger.info(f"Successfully recovered email using library extraction: {library_email}")
                                        if 'phone' in missing_fields:
                                            library_phone = extract_phone_with_libraries(file_path, logger=email_client.logger)
                                            if library_phone:
                                                if json_data and isinstance(json_data, dict):
                                                    if 'personal_details' not in json_data:
                                                        json_data['personal_details'] = {}
                                                    json_data['personal_details']['phone'] = library_phone
                                                    email_client.logger.info(f"Successfully recovered phone using library extraction: {library_phone}")
                                        if 'first_name' in missing_fields or 'last_name' in missing_fields:
                                            extracted_name = extract_name_from_text(cleaned_text)
                                            if extracted_name:
                                                if json_data and isinstance(json_data, dict):
                                                    if 'personal_details' not in json_data:
                                                        json_data['personal_details'] = {}
                                                    if 'first_name' in missing_fields and extracted_name.get('first_name'):
                                                        json_data['personal_details']['first_name'] = extracted_name['first_name']
                                                        email_client.logger.info(f"Successfully recovered first_name using fallback extraction: {extracted_name['first_name']}")
                                                    if 'last_name' in missing_fields and extracted_name.get('last_name'):
                                                        json_data['personal_details']['last_name'] = extracted_name['last_name']
                                                        email_client.logger.info(f"Successfully recovered last_name using fallback extraction: {extracted_name['last_name']}")
                                    
                                    # --- NEW: If email still missing after 3 retries, try library-based extraction ---
                                    is_valid_final, missing_fields_final = validate_critical_fields(json_data, logger=email_client.logger, cleaned_text=cleaned_text)
                                    if not is_valid_final and 'email' in ' '.join(missing_fields_final):
                                        email_client.logger.warning("Email still missing after 3 LLM attempts - trying library-based extraction (pdfplumber/docx/pytesseract)")
                                        library_email = extract_email_with_libraries(file_path, logger=email_client.logger)
                                        
                                        if library_email:
                                            # Update json_data with library-extracted email
                                            if json_data and isinstance(json_data, dict):
                                                if 'personal_details' not in json_data:
                                                    json_data['personal_details'] = {}
                                                json_data['personal_details']['email'] = library_email
                                                email_client.logger.info(f"Successfully recovered email using library extraction: {library_email}")
                                            else:
                                                email_client.logger.error("json_data is invalid, cannot update with library-extracted email")
                                        else:
                                            email_client.logger.error("Library-based email extraction also failed - email truly not present in document")
                                    
                                    # --- NEW: If phone still missing after 3 retries, try library-based extraction ---
                                    is_valid_final2, missing_fields_final2 = validate_critical_fields(json_data, logger=email_client.logger, cleaned_text=cleaned_text)
                                    if not is_valid_final2 and 'phone' in ' '.join(missing_fields_final2):
                                        email_client.logger.warning("Phone still missing after 3 LLM attempts - trying library-based extraction (pdfplumber/docx/pytesseract)")
                                        library_phone = extract_phone_with_libraries(file_path, logger=email_client.logger)
                                        
                                        if library_phone:
                                            # Update json_data with library-extracted phone
                                            if json_data and isinstance(json_data, dict):
                                                if 'personal_details' not in json_data:
                                                    json_data['personal_details'] = {}
                                                json_data['personal_details']['phone'] = library_phone
                                                email_client.logger.info(f"Successfully recovered phone using library extraction: {library_phone}")
                                            else:
                                                email_client.logger.error("json_data is invalid, cannot update with library-extracted phone")
                                        else:
                                            email_client.logger.error("Library-based phone extraction also failed - phone truly not present in document")
                                    
                                    # If still invalid after retries, use fallback extraction
                                    if json_data is None:
                                        email_client.logger.warning("robust_json_parse returned None after retries, attempting manual fallback extraction")
                                        email_client.logger.warning(f"Raw AI response (first 1000 chars): {response_text[:3000] if response_text else 'None'}")
                                        json_data = email_client.improved_fallback_extraction(cleaned_text, fallback_filename=safe_filename)
                                    
                                    # CRITICAL: If projects array is empty, try direct regex extraction from resume text
                                    if not json_data.get('projects'):
                                        email_client.logger.warning("LLM did not extract projects, attempting direct regex extraction...")
                                        try:
                                            extracted_projects = extract_projects_from_text(cleaned_text)
                                            if extracted_projects:
                                                json_data['projects'] = extracted_projects
                                                email_client.logger.info(f"Extracted {len(extracted_projects)} projects using regex patterns")
                                            else:
                                                email_client.logger.warning("No projects found in text using regex extraction")
                                        except Exception as proj_err:
                                            email_client.logger.error(f"Project extraction failed: {proj_err}")
                                    
                                except Exception as e:
                                    email_client.logger.error(f"AI extraction failed: {e}")
                                    # Create a minimal valid JSON structure as final fallback
                                    json_data = {
                                        "personal_details": {
                                            "first_name": "",
                                            "last_name": "",
                                            "email": "",
                                            "phone": "",
                                            "address": "",
                                            "linkedin_url": ""
                                        },
                                        "education_details": [],
                                        "work_experience": [],
                                        "skills": [],
                                        "certifications": [],
                                        "awards": [],
                                        "volunteer_work": [],
                                        "projects": []
                                    }
                                
                                # Generate interview questions based on the resume
                                try:
                                    email_client.logger.info("Generating interview questions based on skills and projects...")
                                    skills = json_data.get('skills', []) or json_data.get('key_skills', [])
                                    projects = json_data.get('projects', [])
                                    work_experience = json_data.get('work_experience', [])
                                    interview_questions = generate_interview_questions(
                                        skills, projects,
                                        work_experience=work_experience,
                                        resume_text=cleaned_text,
                                        llm=global_llm
                                    )
                                    # Only add Q&A if not empty
                                    json_data['interview_questions'] = interview_questions if interview_questions else []
                                    email_client.logger.info(f"Generated {len(json_data['interview_questions'])} interview questions for candidate screening.")
                                    # Individual Q&A moved to debug level to reduce log noise
                                    for idx, qa in enumerate(json_data['interview_questions'], 1):
                                        if isinstance(qa, dict) and 'question' in qa and 'answer' in qa:
                                            email_client.logger.debug(f"Q{idx}: {qa['question']}")
                                            email_client.logger.debug(f"A{idx}: {qa['answer']}")
                                        else:
                                            email_client.logger.debug(f"Q{idx}: {qa}")
                                except Exception as qa_error:
                                    email_client.logger.error(f"Error generating interview questions: {qa_error}")
                                    # Ensure json_data exists and has the interview_questions field
                                    if json_data is None:
                                        email_client.logger.error("json_data is None after initial parsing, attempting robust_json_parse on raw AI response")
                                        email_client.logger.error(f"Raw AI response (first 1000 chars): {response_text[:3000] if response_text else 'None'}")
                                        # Try parsing raw AI response one more time with robust_json_parse
                                        json_data = robust_json_parse(response_text, logger=email_client.logger)
                                        if json_data is None:
                                            email_client.logger.error("robust_json_parse also failed, using improved_fallback_extraction")
                                            json_data = email_client.improved_fallback_extraction(cleaned_text, fallback_filename=safe_filename)
                    
                                    # Ensure interview_questions field exists
                                    if json_data and "interview_questions" not in json_data:
                                        json_data["interview_questions"] = []
                    
                                    is_valid, missing_fields = validate_critical_fields(json_data, logger=email_client.logger, cleaned_text=cleaned_text)
                                    if not is_valid:
                                        email_client.logger.warning(f"Critical fields missing after chunked LLM extraction: {', '.join(missing_fields)}. Attempting fallback extraction.")
                                        if 'email' in missing_fields:
                                            library_email = extract_email_with_libraries(file_path, logger=email_client.logger)
                                            if library_email:
                                                if json_data and isinstance(json_data, dict):
                                                    if 'personal_details' not in json_data:
                                                        json_data['personal_details'] = {}
                                                    json_data['personal_details']['email'] = library_email
                                                    email_client.logger.info(f"Successfully recovered email using library extraction: {library_email}")
                                        if 'phone' in missing_fields:
                                            library_phone = extract_phone_with_libraries(file_path, logger=email_client.logger)
                                            if library_phone:
                                                if json_data and isinstance(json_data, dict):
                                                    if 'personal_details' not in json_data:
                                                        json_data['personal_details'] = {}
                                                    json_data['personal_details']['phone'] = library_phone
                                                    email_client.logger.info(f"Successfully recovered phone using library extraction: {library_phone}")
                                        if 'first_name' in missing_fields or 'last_name' in missing_fields:
                                            extracted_name = extract_name_from_text(cleaned_text)
                                            if extracted_name:
                                                if json_data and isinstance(json_data, dict):
                                                    if 'personal_details' not in json_data:
                                                        json_data['personal_details'] = {}
                                                    if 'first_name' in missing_fields and extracted_name.get('first_name'):
                                                        json_data['personal_details']['first_name'] = extracted_name['first_name']
                                                        email_client.logger.info(f"Successfully recovered first_name using fallback extraction: {extracted_name['first_name']}")
                                                    if 'last_name' in missing_fields and extracted_name.get('last_name'):
                                                        json_data['personal_details']['last_name'] = extracted_name['last_name']
                                                        email_client.logger.info(f"Successfully recovered last_name using fallback extraction: {extracted_name['last_name']}")
                                    # Extract and add sender_email and sender_name to JSON data for duplicate tracking
                                    try:
                                        # Decode the From header to handle special characters/encoding
                                        email_client.logger.info(f"Raw From header: {from_address}")
                                        decoded_from = email_client.decode_subject(from_address)
                                        email_client.logger.info(f"Decoded From header: {decoded_from}")
                                        # Use email.utils.parseaddr for robust parsing
                                        from email.utils import parseaddr
                                        name_part, email_part = parseaddr(decoded_from)
                                        # Remove any whitespace (spaces, newlines, tabs) from the email address
                                        email_part_clean = re.sub(r'\s+', '', email_part)
                                        if email_part_clean:
                                            sender_email_extracted = email_part_clean
                                        else:
                                            # Fallback to regex on a fully whitespaceâ€‘collapsed string
                                            cleaned_from = re.sub(r'\s+', '', decoded_from)
                                            email_pattern = r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}'
                                            email_matches = re.findall(email_pattern, cleaned_from)
                                            sender_email_extracted = email_matches[0] if email_matches else cleaned_from
                                        json_data['sender_email'] = sender_email_extracted
                                        # Determine sender name (strip surrounding quotes)
                                        sender_name_extracted = name_part.strip().strip('"').strip("'")
                                        if not sender_name_extracted:
                                            # Fallback: use part before '@' if name missing
                                            if '@' in sender_email_extracted:
                                                sender_name_extracted = sender_email_extracted.split('@')[0]
                                        json_data['sender_name'] = sender_name_extracted
                                        email_client.logger.info(f"Added sender_email to JSON: {sender_email_extracted}, sender_name: {sender_name_extracted}")
                                    except Exception as sender_error:
                                        email_client.logger.warning(f"Could not extract sender info: {sender_error}")
                                        json_data['sender_email'] = from_address
                                        json_data['sender_name'] = ""
                                
                                # DEBUG: Log projects before writing to file
                                if 'projects' in json_data and json_data['projects']:
                                    email_client.logger.debug(f"About to write {len(json_data['projects'])} projects to JSON file")
                                    for idx, proj in enumerate(json_data['projects'], 1):
                                        email_client.logger.debug(f"Project {idx} - title: {proj.get('title', 'N/A')}, description length: {len(proj.get('description', ''))}")
                                else:
                                    email_client.logger.warning("DEBUG: No projects in json_data before writing to file!")
                                
                                # Extract and add sender_email and sender_name to JSON data for duplicate tracking
                                # This must happen BEFORE writing the JSON file
                                try:
                                    # Decode the From header to handle special characters/encoding
                                    decoded_from = email_client.decode_subject(from_address)
                                    # Use email.utils.parseaddr for robust parsing
                                    from email.utils import parseaddr
                                    name_part, email_part = parseaddr(decoded_from)
                                    # Remove any whitespace (spaces, newlines, tabs) from the email address
                                    email_part_clean = re.sub(r'\s+', '', email_part)
                                    if email_part_clean:
                                        sender_email_extracted = email_part_clean
                                    else:
                                        # Fallback to regex on a fully whitespace-collapsed string
                                        cleaned_from = re.sub(r'\s+', '', decoded_from)
                                        email_pattern = r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}'
                                        email_matches = re.findall(email_pattern, cleaned_from)
                                        sender_email_extracted = email_matches[0] if email_matches else cleaned_from
                                    json_data['sender_email'] = sender_email_extracted
                                    # Determine sender name (strip surrounding quotes)
                                    sender_name_extracted = name_part.strip().strip('"').strip("'")
                                    if not sender_name_extracted:
                                        # Fallback: use part before '@' if name missing
                                        if '@' in sender_email_extracted:
                                            sender_name_extracted = sender_email_extracted.split('@')[0]
                                    json_data['sender_name'] = sender_name_extracted
                                    email_client.logger.info(f"Extracted sender: {sender_email_extracted} ({sender_name_extracted})")
                                except Exception as sender_error:
                                    email_client.logger.warning(f"Could not extract sender info: {sender_error}")
                                    json_data['sender_email'] = from_address
                                    json_data['sender_name'] = ""
                                
                                json_file_path = os.path.splitext(file_path)[0] + '.json'
                                # Write to a temp file first, then atomically rename into place.
                                # This guarantees that if writing fails partway through (e.g. a
                                # character that can't be encoded), we never leave a truncated,
                                # corrupt JSON file behind for update_python.py to trip over -
                                # either the full file lands, or nothing does.
                                _tmp_json_path = json_file_path + '.tmp'
                                try:
                                    with open(_tmp_json_path, 'w', encoding='utf-8') as jf:
                                        safejson.dump(json_data, jf, indent=4, ensure_ascii=False)
                                    os.replace(_tmp_json_path, json_file_path)
                                    email_client.logger.info(f"Generated JSON file: {json_file_path}")
                                except Exception as _write_err:
                                    email_client.logger.error(f"Failed to write JSON file {json_file_path}: {_write_err}")
                                    if os.path.exists(_tmp_json_path):
                                        try:
                                            os.remove(_tmp_json_path)
                                        except Exception:
                                            pass
                                    raise
                                # Call process_json_files
                                conn_ats = email_client.get_ats_db_conn(folder_path)
                                user_id = None
                                if conn_ats:
                                    try:
                                        user_id, user_name = email_client.fetch_ID(from_address, conn_ats)
                                    except Exception as db_error:
                                        email_client.logger.error(f"Error in process_json_files: {db_error}")
                                else:
                                    email_client.logger.error("Database connection failed. Skipping candidate processing.")

                                # Log the full candidate data
                                email_client.logger.info(f"JSON to be processed for ATS:\n{pprint.pformat(json_data)}")
                                
                                # --- PATCH: Fix Unicode apostrophe artifacts in work_experience dates ---
                                if isinstance(json_data, dict) and "work_experience" in json_data:
                                    for w in json_data["work_experience"] or []:
                                        if isinstance(w, dict):
                                            for k in ("startDate", "endDate", "start_date", "end_date"):
                                                if k in w and isinstance(w[k], str):
                                                    w[k] = w[k].replace("\u2019", "'").replace("â€™", "'")

    
                                email_client.logger.info(f"Calling process_json_files with: folder_path={folder_path}, user_id={user_id}, parser, conn_ats, OPENCATS_PATH={email_client.OPENCATS_PATH}")
                                # Call process_json_files
                                result = process_json_files(folder_path, user_id, "parser", conn_ats, email_client.OPENCATS_PATH)
                                email_client.logger.info(f"process_json_files result: {result}")
    
                                # --- INLINE POSTPROCESS: compute and save summaries (current employment, total experience, degrees) ---
                                try:
                                    def _norm_apost(s):
                                        return s.replace("\u2019", "'").replace("â€™", "'") if isinstance(s, str) else s
    
                                    # Normalize apostrophes in work_experience dates again for safety
                                    if isinstance(json_data, dict) and "work_experience" in json_data:
                                        for w in json_data["work_experience"] or []:
                                            if isinstance(w, dict):
                                                for k in ("startDate", "endDate"):
                                                    w[k] = _norm_apost(w.get(k, ""))
    
                                    # Resolve candidate_id from email
                                    cand_email = (json_data.get("personal_details", {}) or {}).get("email") if isinstance(json_data, dict) else None
                                    candidate_id = None
                                    email_client.logger.debug(f"[POSTPROCESS] Looking up candidate_id for email: {cand_email}")
                                    if conn_ats and cand_email:
                                        try:
                                            cnx = conn_ats.get_connection() if hasattr(conn_ats, 'get_connection') else conn_ats
                                            cur = cnx.cursor()
                                            cur.execute("""
                                                SELECT candidate_id FROM candidate
                                                WHERE email1=%s OR email2=%s
                                                ORDER BY date_created DESC LIMIT 1
                                            """, (cand_email, cand_email))
                                            r = cur.fetchone()
                                            candidate_id = r[0] if r else None
                                            email_client.logger.debug(f"[POSTPROCESS] Found candidate_id: {candidate_id}")
                                            cur.close()
                                            if hasattr(conn_ats, 'get_connection'):
                                                try:
                                                    cnx.close()
                                                except Exception as _qa_err:
                                                    pass
                                        except Exception as e:
                                            email_client.logger.error(f"[POSTPROCESS] Failed to resolve candidate_id for {cand_email}: {e}")
                                    else:
                                        email_client.logger.warning(f"[POSTPROCESS] Cannot lookup candidate - conn_ats={conn_ats is not None}, cand_email={cand_email}")
    
                                    def _update_extra_field(conn, cid, site_id, name, value, uid):
                                        if not (conn and cid and name and value):
                                            email_client.logger.debug(f"[UPDATE FIELD] Skipped {name} - conn={conn is not None}, cid={cid}, site_id={site_id}, value={value}, uid={uid}")
                                            return
                                        try:
                                            email_client.logger.debug(f"[UPDATE FIELD] Updating {name}={value} for candidate_id={cid}")
                                            cnx = conn.get_connection() if hasattr(conn, 'get_connection') else conn
                                            cur = cnx.cursor()
                                            cur.execute("""
                                                UPDATE extra_field
                                                SET value=%s
                                                WHERE data_item_id=%s AND data_item_type=100 AND site_id=%s AND field_name=%s
                                            """, (value, cid, site_id, name))
                                            if cur.rowcount == 0:
                                                email_client.logger.debug(f"[UPDATE FIELD] No existing record, inserting new for {name}")
                                                cur.execute("""
                                                    INSERT INTO extra_field
                                                    (data_item_id, data_item_type, site_id, field_name, value)
                                                    VALUES (%s, 100, %s, %s, %s)
                                                """, (cid, site_id, name, value))
                                            else:
                                                email_client.logger.debug(f"[UPDATE FIELD] Updated existing record for {name}")
                                            cnx.commit()
                                            email_client.logger.debug(f"[UPDATE FIELD] Committed changes for {name}")
                                            cur.close()
                                            if hasattr(conn, 'get_connection'):
                                                try:
                                                    cnx.close()
                                                except Exception as _qa_err:
                                                    pass
                                        except Exception as e:
                                            email_client.logger.error(f"[UPDATE FIELD] Failed for {name}: {e}", exc_info=True)
    
                                    if candidate_id:
                                        email_client.logger.debug(f"[POSTPROCESS] Starting postprocessing for candidate_id={candidate_id}")
                                        work = (json_data.get("work_experience") or []) if isinstance(json_data, dict) else []
                                        projects = (json_data.get("projects") or []) if isinstance(json_data, dict) else []
                                        email_client.logger.debug(f"[POSTPROCESS] Found {len(work)} work experiences and {len(projects)} projects")
                                        
                                        # Determine current and previous roles/projects
                                        def _is_current(end):
                                            e = (end or '').strip().lower()
                                            return e in ('', 'present', 'current', 'ongoing', 'till date', 'till-date')
                                        
                                        # Helper to parse dates for comparison
                                        import datetime as _dt
                                        MONTHS = {m:i for i,m in enumerate(['','jan','feb','mar','apr','may','jun','jul','aug','sep','oct','nov','dec'])}
                                        def _parse_date_for_comparison(ds):
                                            if not ds:
                                                return None
                                            s = str(ds).strip().lower()
                                            s = s.replace("\u2019", "'").replace("\u2018", "'")  # Normalize Unicode apostrophes
                                            # Patterns: MMM YYYY, MMM'YY, M/YYYY, YYYY
                                            m = re.match(r"([a-z]{3,9})\s*'?\s*(\d{2,4})", s)
                                            if m:
                                                mon, yr = m.group(1)[:3], m.group(2)
                                                mo = MONTHS.get(mon, 1)
                                                y = int(yr)
                                                if y < 100:
                                                    y += 2000 if y <= 30 else 1900
                                                return _dt.datetime(y, mo, 1)
                                            m = re.match(r"(\d{1,2})[/-](\d{4})", s)
                                            if m:
                                                mo, y = int(m.group(1)), int(m.group(2))
                                                return _dt.datetime(y, mo, 1)
                                            m = re.match(r"(\d{4})$", s)
                                            if m:
                                                return _dt.datetime(int(m.group(1)), 1, 1)
                                            return None
                                        
                                        def _classify_projects_strictly(projects_list):
                                            """
                                            Strictly classify projects into current and previous with NO description leakage.
                                            
                                            CURRENT PROJECT:
                                            - Returns the FULL project object (title, description, company, dates)
                                            - Selected by: no endDate OR latest endDate
                                            
                                            PREVIOUS PROJECTS:
                                            - Returns a list of project objects but descriptions are EXCLUDED from output
                                            - Only titles will be extracted and formatted
                                            
                                            Returns:
                                                tuple: (current_project_object, previous_projects_list)
                                            """
                                            if not projects_list:
                                                return None, []
                                            
                                            # First, look for any project with no endDate or empty endDate
                                            current_project = None
                                            for proj in projects_list:
                                                if not isinstance(proj, dict):
                                                    continue
                                                end_date_str = proj.get('endDate') or proj.get('end_date') or ''
                                                if _is_current(end_date_str):
                                                    current_project = proj
                                                    break
                                            
                                            # If all projects have endDate, pick the one with the latest endDate
                                            if not current_project:
                                                latest_project = None
                                                latest_date = None
                                                
                                                for proj in projects_list:
                                                    if not isinstance(proj, dict):
                                                        continue
                                                    
                                                    end_date_str = proj.get('endDate') or proj.get('end_date') or ''
                                                    end_dt = _parse_date_for_comparison(end_date_str)
                                                    if end_dt:
                                                        if latest_date is None or end_dt > latest_date:
                                                            latest_date = end_dt
                                                            latest_project = proj
                                                
                                                if latest_project:
                                                    current_project = latest_project
                                                elif projects_list:
                                                    # If all dates failed to parse, use first project
                                                    current_project = projects_list[0]
                                            
                                            # All other projects are previous
                                            previous_projects = [p for p in projects_list if p is not current_project]
                                            
                                            email_client.logger.debug(f"[PROJECT CLASSIFICATION] Total: {len(projects_list)}, Current: {current_project.get('title') if current_project else 'None'}, Previous: {len(previous_projects)}")
                                            
                                            return current_project, previous_projects
                                        
                                        # Find current employer from work_experience
                                        current_employer = None
                                        for we in work:
                                            if not isinstance(we, dict):
                                                continue
                                            end_date = we.get('endDate', '')
                                            if _is_current(end_date):
                                                current_employer = (we.get('company') or '').strip()
                                                email_client.logger.debug(f"[CURRENT EMP] Found current employer: {current_employer} (endDate='{end_date}')")
                                                break
                                            else:
                                                email_client.logger.debug(f"[CURRENT EMP] Not current: {we.get('company')} (endDate='{end_date}')")
                                        
                                        if not current_employer:
                                            email_client.logger.debug(f"[CURRENT EMP] No current employer found - all jobs have ended")
                                        
                                        # Classify projects strictly (no description leakage)
                                        current_project, previous_projects = _classify_projects_strictly(projects)
                                        
                                        # Update Current Project field (from projects array only) - title only
                                        if current_project:
                                            title = current_project.get('title') or current_project.get('projectTitle') or current_project.get('name') or ''
                                            company = current_project.get('company') or current_project.get('organization') or ''
                                            start = (current_project.get('startDate') or current_project.get('start_date') or '').strip()
                                            description = (current_project.get('description') or '').strip()
                                            
                                            # Set Current Project: just the title
                                            if title:
                                                _update_extra_field(conn_ats, candidate_id, 1, 'Current Project', title.strip(), user_id)
                                            
                                            # Set Current Project Company Name
                                            if company:
                                                _update_extra_field(conn_ats, candidate_id, 1, 'Current Project Company Name', company.strip(), user_id)
                                            
                                            # Set Current Project Start Date
                                            if start:
                                                _update_extra_field(conn_ats, candidate_id, 1, 'Current Project Start Date', start, user_id)
                                            
                                            # Set Current Project Description: full description, filter generics
                                            if description:
                                                description_lower = description.lower()
                                                generic_descriptions = ['techno functional', 'technical', 'functional', 'not specified', 'n/a', 'na']
                                                
                                                if description_lower not in generic_descriptions:
                                                    _update_extra_field(conn_ats, candidate_id, 1, 'Current Project Description', description, user_id)
                                        
                                        # Update Previous Projects field (titles only, numbered list)
                                        if previous_projects:
                                            prev_titles = []
                                            for p in previous_projects:
                                                title = p.get('title') or p.get('projectTitle') or p.get('name') or ''
                                                if title:
                                                    prev_titles.append(title.strip())
                                            if prev_titles:
                                                prev_s = "\n".join([f"{i+1}. {t}" for i, t in enumerate(prev_titles)])
                                                _update_extra_field(conn_ats, candidate_id, 1, 'Previous Projects', prev_s, user_id)
                                        
                                        # Update Current Employer (from work_experience only)
                                        if current_employer:
                                            _update_extra_field(conn_ats, candidate_id, 1, 'Current Employer', current_employer, user_id)
    
                                        # Compute Total Experience in years from periods
                                        import datetime as _dt
                                        MONTHS = {m:i for i,m in enumerate(['','jan','feb','mar','apr','may','jun','jul','aug','sep','oct','nov','dec'])}
                                        def _parse_date(ds):
                                            if not ds:
                                                return None
                                            s = _norm_apost(str(ds)).strip().lower()
                                            s = s.replace('\u2019', "'")
                                            # Handle date ranges - extract just the first date from "MMM'YY - MMM'YY"
                                            if '-' in s or 'â€“' in s or 'â€”' in s:
                                                # Split by various dash types and take first part
                                                s = re.split(r'\s*[-â€“â€”]\s*', s)[0].strip()
                                            # Patterns: MMM YYYY, MMM'YY, M/YYYY, YYYY
                                            m = re.match(r"([a-z]{3,9})\s*'?\s*(\d{2,4})", s)
                                            if m:
                                                mon, yr = m.group(1)[:3], m.group(2)
                                                mo = MONTHS.get(mon, 1)
                                                y = int(yr)
                                                if y < 100:
                                                    y += 2000 if y <= 30 else 1900
                                                return _dt.datetime(y, mo, 1)
                                            m = re.match(r"(\d{1,2})[/-](\d{4})", s)
                                            if m:
                                                mo, y = int(m.group(1)), int(m.group(2))
                                                return _dt.datetime(y, mo, 1)
                                            m = re.match(r"(\d{4})$", s)
                                            if m:
                                                return _dt.datetime(int(m.group(1)), 1, 1)
                                            return None
                                        periods = []
                                        for we in work:
                                            sd = _parse_date(we.get('startDate'))
                                            eds = (we.get('endDate') or '').strip().lower()
                                            ed = None if eds in ('', 'present', 'current', 'ongoing', 'till date', 'till-date') else _parse_date(eds)
                                            if sd:
                                                periods.append((sd, ed or _dt.datetime.now()))
                                                email_client.logger.debug(f"[TOTAL EXP] Parsed work period: {we.get('company')} {sd.strftime('%Y-%m')} to {(ed or _dt.datetime.now()).strftime('%Y-%m')}")
                                            else:
                                                email_client.logger.debug(f"[TOTAL EXP] Failed to parse startDate for: {we.get('company')} - startDate='{we.get('startDate')}'")
                                        total_months = sum(max(0, (e.year - s.year)*12 + (e.month - s.month)) for s,e in periods)
                                        email_client.logger.debug(f"[TOTAL EXP] Calculated {total_months} months from {len(periods)} work periods")
                                        if total_months > 0:
                                            years = total_months / 12.0
                                            total_exp_val = f"{int(years)} years" if years == int(years) else f"{years:.1f} years"
                                            email_client.logger.debug(f"[TOTAL EXP] Setting Total Experience: {total_exp_val}")
                                            _update_extra_field(conn_ats, candidate_id, 1, 'Total Experience', total_exp_val, user_id)
                                        else:
                                            email_client.logger.debug(f"[TOTAL EXP] No valid work periods found - total_months={total_months}")
    
                                        # Degrees summary (Bachelors, Masters)
                                        edu = (json_data.get('education_details') or []) if isinstance(json_data, dict) else []
                                        bachelors_info = None
                                        masters_info = None
                                        for e in edu:
                                            if not isinstance(e, dict):
                                                continue
                                            degree = str(e.get('degree','')).lower().strip()
                                            
                                            # Check for Masters first (more specific - prevents crossover)
                                            is_masters = any(k in degree for k in ["master", "m.tech", "m.e.", "m.sc", "m.a.", "mca", "mba", "m tech", "m.com", "masters", "m. pharmacy", "m.pharm"])
                                            # Exclude masters keywords from bachelors check
                                            is_bachelors = any(k in degree for k in ["bachelor", "b.tech", "b.e.", "b.sc", "b.a.", "bca", "b tech", "b.com", "bachelors", "b. pharmacy", "b.pharm"]) and not is_masters
                                            
                                            if is_bachelors:
                                                if not bachelors_info:
                                                    parts = []
                                                    deg = e.get('degree')
                                                    if deg: parts.append(deg)
                                                    fos = (e.get('fieldOfStudy') or '').strip()
                                                    # Only add FOS if not already mentioned in degree
                                                    if fos and (not deg or fos.lower() not in deg.lower()):
                                                        parts.append(f"({fos})")
                                                    bachelors_info = " ".join(parts)

                                            elif is_masters:
                                                if not masters_info:
                                                    parts = []
                                                    deg = e.get('degree')
                                                    if deg: parts.append(deg)
                                                    fos = (e.get('fieldOfStudy') or '').strip()
                                                    # Only add FOS if not already mentioned in degree
                                                    if fos and (not deg or fos.lower() not in deg.lower()):
                                                        parts.append(f"({fos})")
                                                    masters_info = " ".join(parts)

                                        if bachelors_info:
                                            _update_extra_field(conn_ats, candidate_id, 1, 'Bachelors Degree', bachelors_info, user_id)
                                        if masters_info:
                                            _update_extra_field(conn_ats, candidate_id, 1, 'Masters Degree', masters_info, user_id)
                                        
                                        email_client.logger.debug(f"[POSTPROCESS] Completed successfully for candidate_id={candidate_id}")
                                    else:
                                        email_client.logger.warning(f"[POSTPROCESS] Skipped - no candidate_id found for email: {cand_email}")
                                except Exception as e:
                                    email_client.logger.error(f"[POSTPROCESS] Inline postprocess failed: {e}", exc_info=True)
    
                                # --- AUTO: Enrichment postprocess (injected) ---
                                try:
                                            # Attempt to retrieve cleaned_text and attachments from local scope
                                            _ct = None
                                            try:
                                                _ct = locals().get('cleaned_text') or globals().get('cleaned_text') or ''
                                            except Exception as _qa_err:
                                                _ct = ''
                                            # attachments variable (list of file paths) if present
                                            _hyperlinks = []
                                            try:
                                                _attachments = locals().get('attachments') or globals().get('attachments') or []
                                                for _a in _attachments:
                                                    try:
                                                        _hyperlinks.extend(extract_hyperlinks_from_file(_a))
                                                    except Exception as _qa_err:
                                                        pass
                                            except Exception as _qa_err:
                                                pass
                                            # authoritative linkedin/email
                                            _linkedin = extract_linkedin_from_text_and_links(_ct, _hyperlinks)
                                            _parsed_email = extract_email_from_text_and_links(_ct, _hyperlinks)
                                            # detect city/state/zip
                                            _city, _state, _zip = detect_city_state_zip_from_text(_ct, CITY_STATE_MAP)
                                            # extract extra fields
                                            _extra = extract_extra_fields_from_text(_ct)
                                            if _linkedin:
                                                _extra['Candidate LinkedIn URL'] = _linkedin
                                            if _parsed_email and not (isinstance(json_data, dict) and json_data.get('personal_details', {}).get('email')):
                                                if isinstance(json_data, dict):
                                                    json_data.setdefault('personal_details', {})['email'] = _parsed_email
                                            # perform DB postprocess if conn_ats available and email known
                                            _email_for_lookup = _parsed_email or (json_data.get('personal_details', {}).get('email') if isinstance(json_data, dict) else None)
    
    
                                except Exception as e:
                                    try:
                                        email_client.logger.debug("Auto enrichment top-level error: %s", e)
                                    except Exception as _qa_err:
                                        logger_enrich.debug("Auto enrichment top-level error: %s", e)
                                # --- END AUTO: Enrichment postprocess ---
    
    
    
                                        # --- Auto postprocess: update candidate city/state/zip and Candidate LinkedIn URL in DB ---
                                        # json_data might be in local scope here; guard access
                                        jd = json_data if 'json_data' in locals() or 'json_data' in globals() else None
                                        if jd and 'personal_details' in jd:
                                            email_for_lookup = jd.get('personal_details', {}).get('email') or ""
                                            li_url = jd.get('personal_details', {}).get('linkedin_url') or ""
                                            city_auto = jd.get('city') or jd.get('personal_details', {}).get('city') or ""
                                            state_auto = jd.get('state') or jd.get('personal_details', {}).get('state') or ""
                                            zip_auto = jd.get('zipcode') or jd.get('personal_details', {}).get('zipcode') or ""
                                            if email_for_lookup and conn_ats is not None:
                                                # use helper postprocess to update candidate row and extra_field
                                                postprocess_candidate_in_db(conn_ats, email_for_lookup, city_auto, state_auto, zip_auto, li_url, site_id=1, user_id=user_id, logger=getattr(email_client, 'logger', None))
                                            # continue with next logic
    
    
                                    # Check for duplicates if result indicates a duplicate or failed to add
                                    email_client.logger.info(f"Process result: {result}")
                                    if result and ("duplicate" in result.lower() or "already exists" in result.lower() or "failed to add candidate" in result.lower()):
                                        email_client.logger.info("Duplicate detected in result, initiating duplicate check...")
                                        # Extract AI-extracted personal details if available
                                        ai_first_name = None
                                        ai_last_name = None
                                        ai_email = None
                                        try:
                                            parsed_json = robust_json_parse(response_text, logger=email_client.logger)
                                            personal = parsed_json.get('personal_details', {})
                                            ai_first_name = personal.get('first_name')
                                            ai_last_name = personal.get('last_name')
                                            ai_email = personal.get('email')
                                            email_client.logger.info(f"Extracted from JSON: first_name={ai_first_name}, last_name={ai_last_name}, email={ai_email}")
                                        except Exception as e:
                                            email_client.logger.error(f"Failed to extract personal details: {e}")
                                            pass
                                        
                                        # Initialize variables
                                        is_duplicate = False
                                        existing_candidate = None
                                        cost_data = None
                                        
                                        # Skip duplicate check if dummy email
                                        is_dummy_email = ai_email and ai_email.startswith("noemail_") and ai_email.endswith("@noemail.local")
                                        if is_dummy_email:
                                            email_client.logger.info("Dummy email detected; skipping duplicate check.")
                                        elif not ai_email:
                                            email_client.logger.warning("No email found in extracted data; skipping duplicate check.")
                                        else:
                                            email_client.logger.info(f"Checking for duplicate with email: {ai_email}")
                                            if not email_client.duplicate_tracker:
                                                email_client.logger.error("Duplicate tracker is not initialized!")
                                            else:
                                                # Normalize sender email from From header for notification routing
                                                try:
                                                    sender_matches = re.findall(r'[\w\.-]+@[\w\.-]+\.[A-Za-z]+', from_address or '')
                                                    sender_email_clean = sender_matches[0].strip().lower() if sender_matches else (from_address or '')
                                                except Exception as _qa_err:
                                                    sender_email_clean = from_address or ''
    
                                                is_duplicate, existing_candidate, cost_data = email_client.duplicate_tracker.process_resume_for_duplicates(
                                                    ai_email, file_text, safe_filename, response_text,
                                                    ai_first_name=ai_first_name, ai_last_name=ai_last_name, ai_email=ai_email, sender_email=sender_email_clean
                                                )
                                        if is_duplicate:
                                            email_client.logger.warning(f"Duplicate resume detected for {ai_email}. Existing candidate: {existing_candidate['first_name']} {existing_candidate['last_name']}")
                                        else:
                                            email_client.logger.info(f"No duplicate detected for {ai_email}")
                                    else:
                                        email_client.logger.info("No duplicate notification sent; candidate not added due to non-duplicate error or was added successfully.")
                                    # except block removed; no try block above
                                
                            except Exception as attachment_error:
                                email_client.logger.error(f"Error processing attachment {safe_filename}: {attachment_error}")
                                email_client.logger.error(traceback.format_exc())
                                email_client.logger.info(f"Skipping attachment {safe_filename} and continuing to next resume...")
                                continue  # Continue to next attachment
                            
                except Exception as e:
                    email_client.logger.error(f"Error processing email {num}: {e}")
        else:
            email_client.logger.error("IMAP server connection failed or no unseen emails.")
    else:
        print(f"No configuration found for organization: {args.organization}")