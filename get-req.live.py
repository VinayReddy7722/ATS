def normalize_unicode_whitespace(text):
    """Replace non-breaking spaces and other invisible unicode whitespace
    with regular ASCII spaces (or nothing, for zero-width characters).

    HTML emails commonly use "&nbsp;" for spacing (especially in
    signatures), which survives HTML->text conversion as a raw U+00A0
    character rather than a plain space. Left alone, this silently breaks
    every substring/regex check downstream that expects normal whitespace
    (e.g. "best regards" in line.lower() will NOT match "best\xa0regards"),
    letting signature blocks and other content slip straight past
    detection. Call this on any text before running signature/greeting/
    heading detection on it.
    """
    if not text:
        return text
    return text.translate(str.maketrans({
        "\xa0": " ",    # non-breaking space (&nbsp;)
        "\u200b": "",   # zero-width space
        "\u200c": "",   # zero-width non-joiner
        "\u200d": "",   # zero-width joiner
        "\u2007": " ",  # figure space
        "\u2060": "",   # word joiner
        "\ufeff": "",   # BOM / zero-width no-break space
    }))


def extract_skills(text):
    """Extract key skills from text using regex.

    Recognizes common label variants used across recruiter emails and
    captures either a same-line comma/semicolon separated list, or a
    following block of bullet-point lines (stopping at the next blank
    line or the next "Label:" style header).
    """
    if not text:
        return []
    skills_patterns = [
        r"Must\s*Have\s*Skills?\s*[:\-][ \t]*(.*)",
        r"Mandatory\s*Skills?\s*[:\-][ \t]*(.*)",
        r"Required\s*Skills?\s*[:\-][ \t]*(.*)",
        r"Primary\s*Skills?\s*[:\-][ \t]*(.*)",
        r"Secondary\s*Skills?\s*[:\-][ \t]*(.*)",
        r"Tech(?:nical)?\s*Stack\s*[:\-][ \t]*(.*)",
        r"Key Skills\s*[:\-][ \t]*(.*)",
        r"Technical Skills\s*[:\-][ \t]*(.*)",
        r"Skills\s*Required\s*[:\-][ \t]*(.*)",
        r"Skills\s*[:\-][ \t]*(.*)",
    ]
    for pattern in skills_patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            same_line = match.group(1).strip()
            if same_line:
                # Same-line list, e.g. "Key Skills: Java, Spring, AWS"
                skills = [s.strip().rstrip(".").strip() for s in re.split(r",|;", same_line) if s.strip()]
                if skills:
                    return skills
            # No same-line content (label is on its own line) — collect the
            # following bullet lines until a blank line or the next header.
            start = match.end()
            remainder = text[start:]
            # Skip the single newline that closes the label line itself
            # (not all leading whitespace, since a real blank line right
            # after should still be treated as "no skills listed").
            if remainder.startswith("\r\n"):
                remainder = remainder[2:]
            elif remainder.startswith("\n"):
                remainder = remainder[1:]
            lines = remainder.splitlines()
            collected = []
            for line in lines:
                stripped = line.strip()
                if not stripped:
                    break
                if re.match(r"^[A-Za-z][A-Za-z /]{2,30}[:\-]\s*\S", stripped) and not re.match(r"^[\-\*•]", stripped):
                    # Looks like the start of the next "Label:" section
                    break
                cleaned = re.sub(r"^[\-\*•]\s*", "", stripped).strip().rstrip(".").strip()
                if cleaned:
                    collected.append(cleaned)
            if collected:
                return collected
    return []
# get-req.py

import imaplib
import email
import html

import re
import mysql.connector
import argparse
import datetime
import pdfplumber
import docx
import os
import json
import hashlib
import shutil
import sys
import collections
import PyPDF2
import subprocess
import time
import pytesseract
from PIL import Image

try:
    from bs4 import BeautifulSoup
except ImportError:
    print("BeautifulSoup4 not installed. HTML parsing will be limited.")
    BeautifulSoup = None
try:
    import html2text
except ImportError:
    html2text = None
from pdf2image import convert_from_path
import unicodedata
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError

# Use LLM Config Manager to get configured LLM (Ollama Local or Hugging Face)
from llm_config_manager import get_llm, get_llm_config
import logging

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('job_requirements.log', encoding='utf-8'),
        logging.StreamHandler(sys.stdout)
    ]
)

# Lazy initialization - will be set when first used
global_llm = None
llm_config = None

# Throttle repeated LLM init attempts after a failure so a dead/unreachable
# Ollama server doesn't add a full connect-timeout delay to every single
# email processed in a batch. After a failure, we skip retrying for
# LLM_INIT_RETRY_COOLDOWN_SEC seconds and immediately raise the cached error
# instead (same effect: caller falls back to regex extraction, just fast).
LLM_INIT_RETRY_COOLDOWN_SEC = 300  # 5 minutes
_llm_init_failed_at = None
_llm_init_last_error = None

def _ensure_llm_initialized():
    """Initialize LLM on first use with proper error handling.

    Throttled: if a previous attempt failed recently (within
    LLM_INIT_RETRY_COOLDOWN_SEC), skip the network attempt entirely and
    re-raise the cached error immediately, instead of waiting through
    another full connect-timeout. This keeps per-email processing fast
    when both Ollama servers are down for an extended period.
    """
    global global_llm, llm_config, _llm_init_failed_at, _llm_init_last_error

    if global_llm is not None:
        return global_llm

    if _llm_init_failed_at is not None:
        elapsed = time.time() - _llm_init_failed_at
        if elapsed < LLM_INIT_RETRY_COOLDOWN_SEC:
            remaining = int(LLM_INIT_RETRY_COOLDOWN_SEC - elapsed)
            logging.debug(
                f"Skipping LLM init retry ({remaining}s left in cooldown); "
                f"last error: {_llm_init_last_error}"
            )
            raise _llm_init_last_error

    try:
        global_llm = get_llm()
        llm_config = get_llm_config()
        logging.info(f"Using LLM Provider: {llm_config.get_provider()}")
        if llm_config.get_provider() == 'ollama_local':
            primary_url = llm_config.config.get('ollama.local.base_url', 'Not configured')
            backup_url = llm_config.config.get('ollama.local.backup_url', 'Not configured')
            model = llm_config.config.get('ollama.local.model', 'Not configured')
            logging.info(f"Ollama Primary URL: {primary_url}")
            logging.info(f"Ollama Backup URL: {backup_url}")
            logging.info(f"Ollama Model: {model}")
        # Success - clear any prior failure state
        _llm_init_failed_at = None
        _llm_init_last_error = None
    except ValueError as e:
        # Clean error message for configuration issues
        print(f"\n{str(e)}")
        _llm_init_failed_at = time.time()
        _llm_init_last_error = e
        raise
    except Exception as e:
        print(f"\nError initializing LLM: {str(e)}")
        _llm_init_failed_at = time.time()
        _llm_init_last_error = e
        raise
    return global_llm



# Recruiter/JD emails frequently pack several "Label: value" fields onto the
# same physical line/paragraph with no real newline between them (e.g.
# "...CTC: 2.5-4.5 LPA Location: Karamadai Job Type: Full-Time Job Overview
# We are looking for..."). A naive `Label\s*[:\-]\s*(.+)` regex only stops at
# the next literal '\n', so it swallows everything up to there - including
# unrelated fields and prose. This bounded helper stops the capture at the
# next KNOWN field/section label as well, not just at a real newline.
JD_FIELD_STOP_LABELS = (
    r"Job Type|Job Overview|About (?:the|us)|Key Responsibilities|What You Will Do|"
    r"Build Quality|Why Join Us|Roles?\s*(?:and|&)\s*Responsibilities|Responsibilities|"
    r"Requirements|Qualifications|Preferred Qualifications|Skills|Key Skills|Technical Skills|"
    r"Years?\s+of\s+Exp(?:erience)?|Experience|Exp|YOE|CTC|Salary|Budget|Notice Period|Interview Process|Duration|"
    r"Job Description|Description|Company|Client|Location|Position|Designation|Role|Title"
)


def extract_bounded_field(text, label_pattern, stop_labels=JD_FIELD_STOP_LABELS):
    """Extract the value after `label_pattern:`/`label_pattern-`, stopping at
    a real newline OR the next known field label - whichever comes first.

    The whitespace between the label and its separator is restricted to
    same-line whitespace ([ \\t]*, not \\s*) on purpose: \\s* would also match
    a newline, letting the search cross onto the NEXT line and misread a
    bullet-list marker ("- Some item") there as if it were this label's own
    ":"/"-" separator - silently deleting or merging content across bullets
    in a hyphen-bulleted list. Same reasoning applies to the stop-labels
    lookahead below.
    """
    if not text:
        return None
    match = re.search(
        rf"(?:{label_pattern})[ \t]*[:\-]\s*(.+?)(?=\n|(?:{stop_labels})[ \t]*[:\-]|$)",
        text,
        re.IGNORECASE,
    )
    return match.group(1).strip() if match else None


def tidy_experience_value(value):
    """Defense-in-depth: if an 'experience' value is implausibly long, it's
    almost certainly JD prose that leaked in from a missing newline. Try to
    pull out just the years/range pattern; otherwise drop it rather than
    storing a paragraph of prose in the experience field."""
    if not isinstance(value, str):
        return value
    v = value.strip()
    if not v or len(v) <= 60:
        return v
    m = re.search(r"\d+\s*[-\u2013\u2014]?\s*\+?\s*(?:to)?\s*\d*\s*\+?\s*(?:years?|yrs?)", v, re.IGNORECASE)
    if m:
        return m.group(0).strip()
    return "not specified"


def infer_state_for_city(city_name):
    """Ask the LLM which state/province a city is in, returning a validated
    state name or None (never garbage). Callers should fall back to
    "not specified" when this returns None.

    Fixes a bug where a multi-line JSON response like:
        {
          "state": "Tamil Nadu"
        }
    was truncated to just its first line ("{") by a premature
    `.split("\\n")[0]`, BEFORE the JSON-parsing attempt ever ran. The lone
    "{" would then fail json.loads() silently and get treated as a "valid"
    state name because there was no real validation beyond length/emptiness.
    """
    if not city_name:
        return None
    try:
        llm = _ensure_llm_initialized()
        prompt = (
            f"What state or province is the city '{city_name}' located in? "
            f"Return ONLY the state name as plain text, nothing else. Example: Karnataka"
        )
        response = llm.invoke(prompt)
        if not response:
            return None
        raw = response.strip().strip('"').strip("'")

        # Try parsing the FULL response as JSON first (it may be multi-line -
        # do NOT split on newline before this, or a multi-line JSON object
        # gets truncated down to just its opening "{").
        inferred = None
        try:
            import json
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                inferred = parsed.get("state") or parsed.get("State")
            elif isinstance(parsed, str):
                inferred = parsed
        except (json.JSONDecodeError, ValueError):
            pass

        if not inferred:
            # Not JSON (or JSON without a usable state key) - fall back to
            # treating the response as plain text, first line only.
            inferred = raw.split("\n")[0].strip()
            inferred = inferred.replace("Answer:", "").replace("State:", "").strip()

        if not inferred:
            return None
        inferred = str(inferred).strip()

        # Strict validation: a real state/province name is letters/spaces/
        # punctuation only - reject anything with digits, braces, quotes,
        # colons, or refusal phrases ("I don't know", etc). This is what
        # catches a stray "{" or any other non-answer before it reaches the DB.
        if not re.fullmatch(r"[A-Za-z][A-Za-z .&'\-]{1,49}", inferred):
            print(f"[WARN] LLM returned an invalid/unparseable state for '{city_name}': {inferred!r} - discarding.")
            return None
        if inferred.lower().startswith(("i don't", "i cannot", "unknown", "n/a")):
            print(f"[WARN] LLM could not determine a state for '{city_name}': {inferred!r} - discarding.")
            return None

        return inferred
    except Exception as e:
        print(f"[ERROR] LLM state inference failed for '{city_name}': {e}")
        return None


def get_db_config():
    """Get database configuration."""
    return {
        "host": "localhost",
        "user": "atsadmin",  # Using the correct username from get-mail.py
        "password": "admin123",
        "database": "ats",
        "raise_on_warnings": True,
        "autocommit": False,
    }


def connect_db(db_config):
    """Connect to the database."""
    try:
        conn = mysql.connector.connect(**db_config)
        print(f"Successfully connected to database: {db_config['database']}")
        return conn
    except Exception as e:
        print(f"Error connecting to database: {e}")
        return None


def extract_text_from_attachment(filepath):
    """Extract text from an attachment file."""
    if filepath.lower().endswith(".pdf"):
        text = ""
        import traceback
        try:
            with pdfplumber.open(filepath) as pdf:
                for page in pdf.pages:
                    # Extract standard text from the page
                    try:
                        page_text = page.extract_text()
                        if page_text:
                            text += page_text + "\n"
                    except Exception as page_text_error:
                        print(f"[ERROR] Failed to extract text from page in {filepath}: {page_text_error}")
                        traceback.print_exc()

                    # Use OCR to extract text from any images on the page
                    try:
                        img = page.to_image(resolution=300).original
                        ocr_text = pytesseract.image_to_string(img)
                        if ocr_text.strip():
                            text += "\n" + ocr_text
                    except Exception as ocr_error:
                        print(f"Warning: OCR extraction failed for a page in {filepath}: {ocr_error}")
                        traceback.print_exc()
            return text
        except Exception as e:
            print(f"PDF extraction failed for {filepath}: {e}")
            traceback.print_exc()
            return ""
    elif filepath.lower().endswith(".docx"):
        try:
            doc = docx.Document(filepath)
            full_text = []
            # Headers
            for section in doc.sections:
                header = section.header
                for table in header.tables:
                    for row in table.rows:
                        for cell in row.cells:
                            for paragraph in cell.paragraphs:
                                full_text.append(paragraph.text)
                for paragraph in header.paragraphs:
                    full_text.append(paragraph.text)
            # Body
            for table in doc.tables:
                for row in table.rows:
                    for cell in row.cells:
                        for paragraph in cell.paragraphs:
                            full_text.append(paragraph.text)
            for paragraph in doc.paragraphs:
                full_text.append(paragraph.text)
            # Footers
            for section in doc.sections:
                footer = section.footer
                for table in footer.tables:
                    for row in table.rows:
                        for cell in row.cells:
                            for paragraph in cell.paragraphs:
                                full_text.append(paragraph.text)
                for paragraph in footer.paragraphs:
                    full_text.append(paragraph.text)
            return "\n".join(full_text)
        except Exception as e:
            print(f"Error extracting from docx {filepath}: {e}")
            return ""
    elif filepath.lower().endswith(".txt"):
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()
    elif filepath.lower().endswith(".doc"):
        import subprocess

        try:
            result = subprocess.run(
                ["antiword", filepath], capture_output=True, text=True, check=True
            )
            return result.stdout
        except Exception as e:
            print(f"Error extracting .doc: {e}")
            return ""
    else:
        return ""


# Explicit "Title: X" style marker lines, in priority order (first group that
# yields a plausible role name wins).
_TITLE_MARKER_LABELS = [
    r"job\s*title|title",
    r"position(?:\s*name)?",
    r"role|opening|requirement",
]


def _looks_like_role_title(value):
    """Reject marker values that are clearly not a role name (counts, filler, too long)."""
    v = (value or "").strip()
    if not v or len(v) > 80 or len(v.split()) > 10:
        return False
    if not re.search(r"[A-Za-z]{3,}", v):
        return False
    if re.fullmatch(r"(?i)(\d+|one|two|three|four|five)(\s*(positions?|openings?|nos?\.?|vacanc(?:y|ies)))?\W*", v):
        return False
    if v.lower() in {"not specified", "n/a", "na", "none", "tbd", "below", "as below"}:
        return False
    return True


def title_from_email_markers(text):
    """Return the title exactly as written on an explicit marker line of the
    email ("Title – X", "Job Title: X", "Position: X", ...), or None."""
    if not text:
        return None
    text = normalize_unicode_whitespace(text)
    for label in _TITLE_MARKER_LABELS:
        pattern = rf"(?im)^[ \t*_>\u2022\-]*(?:{label})[ \t]*[:\-\u2013\u2014][ \t]*(.+?)[ \t*_]*$"
        for m in re.finditer(pattern, text):
            candidate = m.group(1).strip()
            candidate = re.sub(r"^[ \t.,;:'\"*_\-\u2013\u2014]+|[ \t.,;:'\"*_\-\u2013\u2014]+$", "", candidate)
            candidate = re.sub(r"\s{2,}", " ", candidate)
            if _looks_like_role_title(candidate):
                return candidate
    return None


def _title_match_key(s):
    """Lowercase, punctuation-insensitive key (keeps # and + so C#/C++ survive)."""
    s = normalize_unicode_whitespace(s or "").lower()
    return re.sub(r"[^a-z0-9#+]+", " ", s).strip()


def title_is_written_in_email(title, text, subject=None):
    """True only if the title is genuinely WRITTEN AS A TITLE in the email.

    - Subject: the title may appear anywhere in it (subjects are short).
    - Body: the title must stand on its own line, or open a short line that
      continues with a separator ("Java Developer - Hyderabad"). A phrase that
      merely appears INSIDE a sentence ("...experience in quality assurance and
      test automation.") is NOT a title - that is exactly how an invented title
      would otherwise slip through a simple substring check.
    """
    key = _title_match_key(title)
    if not key:
        return False
    if f" {key} " in f" {_title_match_key(subject)} ":
        return True
    words = (title or "").split()
    if not words:
        return False
    opener = re.compile(
        r"\s*" + r"\s+".join(re.escape(w) for w in words) + r"\s*[\-\u2013\u2014|,(:/]",
        re.IGNORECASE,
    )
    for raw in normalize_unicode_whitespace(text or "").splitlines():
        line = raw.strip(" \t*_>\u2022-\u2013\u2014")
        if not line:
            continue
        line_key = _title_match_key(line)
        if line_key == key:
            return True
        if len(line) <= 100 and line_key.startswith(key + " ") and opener.match(line):
            return True
    return False


def enforce_title_from_email(llm_title, text, subject=None):
    """The title must be FETCHED from the email, never invented.

    1. An explicit Title:/Job Title:/Position:/... line in the email always wins.
    2. Otherwise the LLM title is kept only if it is really written in the email
       body or subject.
    3. Otherwise "not specified" (process_email then skips a job order with no title
       instead of inserting a made-up one).
    """
    llm_title = llm_title.strip() if isinstance(llm_title, str) else ""
    marker_title = title_from_email_markers(text)
    if marker_title:
        if _title_match_key(marker_title) != _title_match_key(llm_title):
            print(f"[PATCH] Title taken from the email's own title line: '{marker_title}' (LLM returned '{llm_title}')")
        return marker_title
    if llm_title and llm_title.lower() != "not specified":
        if title_is_written_in_email(llm_title, text, subject):
            return llm_title
        print(f"[PATCH] LLM title '{llm_title}' is not written anywhere in the email - rejecting it as invented.")
    return "not specified"


def extract_job_order_json(text, subject=None):
    # Truncate text if too long (allow more context for full description extraction)
    max_length = 12000  # Increased to capture full descriptions
    if len(text) > max_length:
        text = text[:max_length]
    example_json = """{
  "title": "Software Developer (C# SDET)",
  "company": "iAgami",
  "description": "Full job description here...",
  "key_skills": ["C#", "SDET", "API Testing"],
  "experience": "5-8 Years",
  "location": "Remote",
  "type": "Remote",
    "status": "Active",
  "start_date": "",
    "Q & A": []
}"""
    print(f"[DEBUG] extract_job_order_json called with subject='{subject}', text length={len(text)}")
    
    prompt = f"""Extract the following fields from this job posting and return ONLY a valid JSON object:
Fields: title, company, description, key_skills (array), experience, location, type, status, start_date, Q & A (array).

CRITICAL INSTRUCTIONS FOR TITLE (FETCH IT FROM THE EMAIL - NEVER INVENT IT):
The title must be COPIED, word for word, from text that is actually written in the email. You are extracting, not writing.
PRIORITY ORDER - use the FIRST source that yields a role name:
1. Explicit marker line in the body text (HIGHEST PRIORITY):
   - A line containing "Job Title", "Title", "Position", "Role", "Opening" or "Requirement" followed by ":", "-", "–" or "—"
   - Examples: "Job Title: Senior Java Developer" -> "Senior Java Developer"; "Title – QA Automation for Sharepoint" -> "QA Automation for Sharepoint"; "Position: Data Analyst" -> "Data Analyst"
   - Copy ONLY the text after the marker on that same line (drop the label itself and any surrounding * or _ formatting characters)
   - Keep the title exactly as written, including qualifiers in brackets such as "(UK Code)" - they are part of the title
2. Email Subject line (SECOND PRIORITY), only when the subject itself contains a clear role name:
   - Remove filler words such as "Opening for", "Requirement for", "Hiring:", "Job:", "JD:", "FW:", "RE:", "Fwd:" and keep the role name exactly as written
   - Do NOT use the whole subject if it also contains company names, locations or unrelated text
3. The first line of the posting, ONLY IF that line is itself written as a job role name (a short noun phrase such as "Senior Java Developer"):
   - Never use a sentence, a section heading (Responsibilities, Qualifications, Key Skills, ...) or a metadata line (Client, Company, Location, Exp, ...)
4. If none of the above gives a role name, set title to "not specified".
   - "not specified" is the CORRECT answer for text that has no title line, for example a chunk that only contains qualifications, skills or responsibilities.

TITLE RULES:
- NEVER invent, guess, infer, paraphrase, shorten, expand, reorder or "improve" the title. Every word of the title must appear in the email text in the same form.
- NEVER build a title from the responsibilities, skills, technologies, description or company name. Example: if the text only lists "Bachelor's degree ... 3-5 years of experience in quality assurance and test automation", the title is "not specified" - do NOT write "Quality Assurance and Test Automation".
- Do NOT add technologies, seniority levels, locations, departments, salary or contract type that are not part of the written title.
- Do NOT use company/client names, team descriptions or project names as the title.
- If the role spans two lines joined by a dash/newline (e.g., "HMI Engineer -\nKotlin"), combine into one: "HMI Engineer - Kotlin"
- The ONLY changes allowed to the copied title: remove leading/trailing spaces, dots, commas, semicolons, colons, quotes, asterisks and dashes, and collapse repeated spaces into one. Do NOT remove characters in the middle of the title (keep the hyphen in "Full-Stack", keep ".NET", "C#" and brackets).

CRITICAL INSTRUCTIONS FOR KEY_SKILLS:
- Look for explicit skill sections first: "Key Skills", "Technical Skills", "Skills Required", "Must Have Skills", "Mandatory Skills", "Required Skills", "Primary Skills", "Secondary Skills", "Tech Stack", "Technologies" — followed by ":" or "-" and a comma/semicolon/bullet separated list.
- If no explicit skills section exists, infer 3-10 concrete technical skills, tools, frameworks, languages, or platforms mentioned anywhere in the job posting (e.g. in responsibilities, requirements, or qualifications sections).
- Each skill should be a short, standalone term (e.g. "Java", "Spring Boot", "AWS", "Kubernetes", "SQL") — not a full sentence or responsibility.
- Split combined lists on commas, semicolons, "and", or "/" into individual skills.
- Do NOT include soft skills like "communication", "leadership", "teamwork" unless no technical skills are present at all.
- Do NOT leave key_skills empty if any technology, tool, or programming language is mentioned anywhere in the text.

CRITICAL INSTRUCTIONS FOR DESCRIPTION:
- Extract the COMPLETE job description including ALL responsibilities, requirements, qualifications, technical details, and job-related information.
- The description field MUST contain the full text from "Job Description" section through "Qualifications" section.
- Include ALL bullet points, responsibilities, requirements, and qualifications.
- Do NOT truncate or shorten the description - include everything from the job posting.
- EXCLUDE from description: client name lines, company name lines, salary information, budget information, contact details (phone, email), shift timings.
- INCLUDE in description: all responsibilities, requirements, qualifications, skills needed, job duties, technical details, experience requirements, education requirements, key skills required.
- If you see text like "The [Company] team at [Location] supports..." this is CONTEXT, not the main description. Include it but make sure to include the actual job responsibilities FIRST.

OTHER INSTRUCTIONS:
- If a field is missing, use 'not specified' or an empty value.
- Never invent or guess the title, company, location, experience, type or start_date: copy each one from the text, or use 'not specified' if it is not written there.
- Do NOT put any fields inside the description.
- Do NOT add extra text or explanations.
- All fields must be at the root level of the JSON object.
- Return ONLY ONE job posting. If you see multiple job postings in the text, extract only the FIRST one.

Example:
{example_json}

Email Subject: {subject if subject else "Not provided"}

Job Posting:
{text}

JSON OUTPUT:"""
    # Use configured LLM to get the response with a hard timeout to avoid hangs
    def _invoke_llm_with_timeout(prompt_str: str, timeout_sec: int = 25):
        print(f"[DEBUG] Invoking LLM with timeout={timeout_sec}s (input chars={len(prompt_str)})")
        llm = _ensure_llm_initialized()
        with ThreadPoolExecutor(max_workers=1) as ex:
            fut = ex.submit(llm.invoke, prompt_str)
            try:
                return fut.result(timeout=timeout_sec)
            except FuturesTimeoutError:
                print("[WARN] LLM call timed out.")
                return None
            except Exception as e:
                print(f"[ERROR] LLM invocation error: {e}")
                return None
    try:
        response_text = _invoke_llm_with_timeout(prompt, timeout_sec=25)
    except Exception as e:
        print(f"[ERROR] Unexpected failure invoking LLM: {e}")
        response_text = None
    print("[DEBUG] Raw LLM output:", response_text)
        # Clean up LLM output: robustly extract only the first JSON object
    if response_text:
        response_text = response_text.strip()
        # Remove code block markers
        if response_text.startswith("```json"):
            response_text = response_text[len("```json"):].lstrip("\n")
        if response_text.startswith("```"):
            response_text = response_text[len("```"):].lstrip("\n")
        if response_text.endswith("```"):
            response_text = response_text[:-3].rstrip("\n")
        # Extract the first complete JSON object using balanced braces.
        # This avoids truncation when nested objects are present.
        def _extract_first_json_object(payload: str):
            start = payload.find("{")
            if start == -1:
                return None

            depth = 0
            in_string = False
            escaped = False

            for i in range(start, len(payload)):
                ch = payload[i]

                if in_string:
                    if escaped:
                        escaped = False
                    elif ch == "\\":
                        escaped = True
                    elif ch == '"':
                        in_string = False
                    continue

                if ch == '"':
                    in_string = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        return payload[start : i + 1]

            return None

        extracted_object = _extract_first_json_object(response_text)
        if extracted_object:
            response_text = extracted_object
        else:
            # fallback: try to extract first JSON array
            array_match = re.search(r'\[[\s\S]*?\]', response_text)
            if array_match:
                response_text = array_match.group(0)
            else:
                # fallback: try to find first '{' or '['
                idx1 = response_text.find("{")
                idx2 = response_text.find("[")
                idx = min([i for i in [idx1, idx2] if i != -1], default=-1)
                if idx > 0:
                    response_text = response_text[idx:]
        if not response_text or not response_text.strip().startswith("{"):
            print("[INFO] LLM extraction failed, using regex fallback.")
            fallback_job = simple_regex_job_extraction(text, subject)
            if (
                fallback_job
                and fallback_job.get("title") != "not specified"
                and fallback_job.get("company") != "not specified"
            ):
                print("[INFO] Using regex fallback extraction for ATS insert.")
                return fallback_job
            else:
                # As a last resort, create a minimal job order
                company, title = extract_company_and_title(text)
                print("[INFO] Using minimal fallback for ATS insert.")
                return {
                    "title": title,
                    "company": company,
                    "description": "not specified",
                    "key_skills": [],
                    "experience": "not specified",
                    "location": "not specified",
                    "type": "not specified",
                    "status": "Active",  # Default status to Active
                    "start_date": "not specified",
                    "duration": "60 days",  # Default duration to 60 days
                    "Q & A": [],
                }
    else:
        # No response from LLM; perform regex/minimal fallback immediately
        print("[INFO] No LLM response, using regex/minimal fallback.")
        fallback_job = simple_regex_job_extraction(text, subject)
        if fallback_job and is_valid_job_order(fallback_job):
            print(f"[INFO] Using regex fallback for ATS insert: {fallback_job.get('title')} at {fallback_job.get('company')}")
            return fallback_job
        # Try to extract company and title from text
        company, title = extract_company_and_title(text)
        # Try to extract key skills from text (both Key Skills and Technical Skills)
        key_skills = extract_skills(text)
        print("[INFO] Using minimal fallback for ATS insert.")
        return {
            "title": title,
            "company": company,
            "description": "not specified",
            "key_skills": key_skills,
            "experience": "not specified",
            "location": "not specified",
            "type": "not specified",
            "status": "Active",
            "start_date": "not specified",
            "duration": "60 days",
            "Q & A": [],
        }
    import json
    try:
        job_data = json.loads(response_text)
        # The title must be fetched from the email, never invented: prefer the
        # email's own "Title:" line, otherwise only accept an LLM title that is
        # really written in the email/subject, else "not specified".
        job_data["title"] = enforce_title_from_email(job_data.get("title"), text, subject)
        # Fallback for missing title/company
        llm_title = job_data.get("title", "not specified")
        llm_company = job_data.get("company", "not specified")
        
        if llm_title == "not specified" or llm_company == "not specified":
            company, title = extract_company_and_title(text)
            print(f"[DEBUG] Fallback extraction: company='{company}', title='{title}'")
            # Only override if LLM didn't find it AND regex found something valid
            if llm_company == "not specified" and company != "not specified":
                job_data["company"] = company
            if llm_title == "not specified" and title != "not specified":
                job_data["title"] = title
        
        # Clean the description to remove client/salary/budget information
        if job_data.get("description") and job_data["description"] != "not specified":
            original_desc = job_data["description"]
            cleaned_desc = sanitize_description_from_email(original_desc)
            if cleaned_desc and len(cleaned_desc) > 20:
                job_data["description"] = cleaned_desc
                if len(cleaned_desc) < len(original_desc) * 0.5:
                    print(f"[DEBUG] Cleaned description removed significant content ({len(original_desc)} -> {len(cleaned_desc)} chars)")
            else:
                print(f"[WARN] Description cleaning resulted in empty/short text, keeping original")

        # Supplement LLM-extracted key_skills with regex-extracted skills.
        # The LLM sometimes misses or under-extracts skills (especially when the
        # email uses "Technical Skills"/"Must Have Skills" labels rather than
        # plain "Key Skills"), so merge in anything extract_skills() finds via
        # regex rather than relying on the LLM output alone.
        llm_skills = job_data.get("key_skills") or []
        if not isinstance(llm_skills, list):
            llm_skills = [s.strip() for s in str(llm_skills).split(",") if s.strip()]
        regex_skills = extract_skills(text)
        if regex_skills:
            seen_lower = {s.strip().lower() for s in llm_skills if s and s.strip()}
            merged_skills = list(llm_skills)
            for skill in regex_skills:
                if skill.strip().lower() not in seen_lower:
                    merged_skills.append(skill.strip())
                    seen_lower.add(skill.strip().lower())
            if len(merged_skills) != len(llm_skills):
                print(f"[DEBUG] Supplemented key_skills via regex: {llm_skills} -> {merged_skills}")
            job_data["key_skills"] = merged_skills
        else:
            job_data["key_skills"] = llm_skills

        # Fill missing fields with defaults
        fields = [
            "title",
            "company",
            "description",
            "key_skills",
            "experience",
            "location",
            "type",
            "status",
            "start_date",
            "duration",
            "Q & A",
        ]
        for field in fields:
            if field not in job_data or job_data[field] in [None, "", [], {}]:
                if field == "key_skills" or field == "Q & A":
                    job_data[field] = []
                elif field == "status":
                    job_data[field] = "Active"  # Default status to Active
                elif field == "duration":
                    job_data[field] = "60 days"  # Default duration to 60 days
                else:
                    job_data[field] = "not specified"
        # Validate job order but allow "not specified" for company (will be filled from email header)
        if is_valid_job_order(job_data, require_company=False):
            print(f"[INFO] Using LLM extraction for ATS insert: {job_data.get('title', 'N/A')} at {job_data.get('company', 'N/A')}")
            return job_data
        else:
            print(f"[DEBUG] Rejected: invalid job order")
    except json.JSONDecodeError as e:
        print(f"[DEBUG] JSON parsing failed: {e}")
        # Try regex fallback for this chunk
        fallback_job = simple_regex_job_extraction(response_text, subject)
        if fallback_job and is_valid_job_order(fallback_job):
            print(f"[DEBUG] Using regex fallback for failed JSON chunk: {fallback_job.get('title', 'N/A')} at {fallback_job.get('company', 'N/A')}")
            print(f"[INFO] Using regex fallback for ATS insert.")
            return fallback_job
        else:
            print(f"[DEBUG] Regex fallback also failed for chunk")
    # As a last resort, create a minimal job order
    print(f"[DEBUG] extract_company_and_title result: company='{extract_company_and_title(text)[0]}', title='{extract_company_and_title(text)[1]}'")
    company, title = extract_company_and_title(text)
    print(f"[INFO] Using minimal fallback for ATS insert.")
    return {
        "title": title,
        "company": company,
        "description": "not specified",
        "key_skills": [],
        "experience": "not specified",
        "location": "not specified",
        "type": "not specified",
        "status": "Active",  # Default status to Active
        "start_date": "not specified",
        "duration": "60 days",  # Default duration to 60 days
        "Q & A": [],
    }


def simple_regex_job_extraction(text, subject=None):
    import re

    job = {}

    def _clean_value(v):
        if v is None:
            return "not specified"
        s = html.unescape(str(v)).strip()
        # Remove leading bullets/dashes/colons that often come from "Field :- value" formats.
        s = re.sub(r"^[\s\-–—•:]+", "", s).strip()
        s = re.sub(r"\s{2,}", " ", s)
        return s if s else "not specified"

    # Try to extract title with multiple patterns
    title_patterns = [
        r"(Designation)\s*[:\-]+\s*(.+)",  # Common in Indian IT job postings
        r"(Job Title|Title|Position|Role)\s*[:\-\u2013\u2014]\s*(.+)",
        r"(Job Title|Title|Position|Role)\s*[–—-]\s*(.+)",  # Unicode en/em dash or hyphen
        r"(Job Title|Title|Position|Role)\s*:\s*(.+)",
        r"Title\s*[–—-]\s*(.+)",
        r"Title\s*:\s*(.+)",
        r"Role\s*[–—-]\s*(.+)",
        r"Role\s*:\s*(.+)",
        r"Position\s*[–—-]\s*(.+)",
        r"Position\s*:\s*(.+)",
    ]
    job["title"] = "not specified"
    for pattern in title_patterns:
        title_match = re.search(pattern, text, re.IGNORECASE)
        if title_match:
            extracted_title = title_match.group(len(title_match.groups())).strip()
            # Strip leading/trailing special characters and collapse internal spaces
            extracted_title = re.sub(r'^[ \t.,;:\'"-]+|[ \t.,;:\'"-]+$', '', extracted_title)
            extracted_title = re.sub(r' {2,}', ' ', extracted_title)
            job["title"] = html.unescape(extracted_title)
            break

    # Fallback: Look for section header style titles (e.g., 'Employment - FTE')
    if job["title"] == "not specified":
        # Look for lines that are all-caps or Title Case and not client/company lines
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        for i, line in enumerate(lines):
            # Skip lines that are client/company or too short
            if re.match(r"^(Client|Company|From|To|Date|Subject)[:\-]", line, re.IGNORECASE):
                continue
            # Look for lines with a dash and at least one word on each side
            # Exclude lines starting with digits to avoid matching "5to-20years...-..." body sentences
            if re.match(r"^[A-Za-z .&]+\s*[-–—]\s*[A-Za-z0-9 .&]+$", line):
                job["title"] = line.strip()
                break
        # If still not found, use the first non-client/company, non-empty line as a last resort
        if job["title"] == "not specified":
            for line in lines:
                if re.match(r"^(Client|Company|From|To|Date|Subject)[:\-]", line, re.IGNORECASE):
                    continue
                if len(line) > 6:
                    job["title"] = line.strip()
                    break

    # Try to extract company with multiple patterns
    company_patterns = [
        r"(Company Name|Company|Client Name|Client)\s*[:\-]\s*(.+)",
        r"Client\s*:\s*(.+)",  # Handle 'Client:' pattern
        r"Company\s*:\s*(.+)",
        r"Client[- ]([A-Za-z0-9 .&]+)",  # Handle 'Client- Goldman Sachs' or 'Client Goldman Sachs'
    ]
    job["company"] = "not specified"
    for pattern in company_patterns:
        company_match = re.search(pattern, text, re.IGNORECASE)
        if company_match:
            # For the last pattern, group(1) is the company
            if pattern == r"Client[- ]([A-Za-z0-9 .&]+)":
                job["company"] = company_match.group(1).strip()
            else:
                job["company"] = company_match.group(len(company_match.groups())).strip()
            break
    job["company"] = _clean_value(job.get("company", "not specified"))

    # Try to extract description
    desc_match = re.search(
        r"(Job Summary|Description|Job Description)\s*[:\-]\s*(.+?)(?:Key Responsibilities|Requirements|$)",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    if desc_match:
        job["description"] = desc_match.group(2).strip()
    else:
        job["description"] = "not specified"

    # Clean the extracted description: strip signature blocks (Best Regards,
    # name/title, phone, email, website links, etc.), greetings, and
    # company/salary/budget lines. This matters especially here because the
    # regex above has no reliable stop boundary when the email doesn't
    # contain "Key Responsibilities"/"Requirements" right after the
    # description - without this, it falls through to end-of-string and
    # captures the whole signature block along with the real description.
    if job["description"] and job["description"] != "not specified":
        cleaned_fallback_desc = sanitize_description_from_email(job["description"])
        if cleaned_fallback_desc and len(cleaned_fallback_desc) > 20:
            job["description"] = cleaned_fallback_desc

    # Try to extract location
    loc_val = extract_bounded_field(text, r"Location")
    job["location"] = _clean_value(loc_val) if loc_val else "not specified"

    # Try to extract type
    type_val = extract_bounded_field(text, r"Employment Type|Job Type|Type")
    job["type"] = _clean_value(type_val) if type_val else "not specified"

    # Try to extract experience.
    # Recognizes the full word "Experience" as well as common abbreviations:
    # "Exp", "Exp.", "Total Exp", "Relevant Exp", "Yrs of Exp", "YOE".
    exp_val = extract_bounded_field(
        text,
        r"Years?\s+of\s+Exp(?:erience)?|Total\s+Exp(?:erience)?|Relevant\s+Exp(?:erience)?|"
        r"Overall\s+Exp(?:erience)?|Experience|Exp|YOE",
    )
    if exp_val:
        job["experience"] = tidy_experience_value(_clean_value(exp_val))
    else:
        # Handle "Experience 3years to 15 years" / "Exp 3-15 yrs" format (no colon/dash separator)
        exp_range_match = re.search(
            r"(?:Experience|Exp\.?)\s+(\d+\s*(?:years?|yrs?)?\s*(?:to|-)\s*\d+\s*(?:years?|yrs?)?)",
            text, re.IGNORECASE
        )
        if exp_range_match:
            job["experience"] = _clean_value(exp_range_match.group(1))
        else:
            job["experience"] = "not specified"

    # Key skills: use the same robust extract_skills() helper as the LLM path
    # (recognizes Key Skills/Must Have Skills/Mandatory Skills/Tech Stack/etc.,
    # and handles both same-line comma lists and multi-line bullet lists)
    # instead of a narrower inline comma-split.
    job["key_skills"] = extract_skills(text)

    # Fill in the rest
    job["status"] = "Active"  # Default status to Active
    job["start_date"] = "not specified"
    job["duration"] = "60 days"  # Default duration to 60 days
    job["Q & A"] = []
    return job


def clean_company_name(name):
    """Cleans the company name by removing prefixes and normalizing characters."""
    if not name:
        return name

    # First, remove asterisks and other markdown/formatting characters
    name = name.replace("*", "").replace("_", "").replace("`", "").strip()

    # Then remove common prefixes like "Client Name :", "Client:", "Company:", "Name :", "Client – ", "Client - ", "Client ", etc.
    # Allow optional separator (colon, dash, or just space) after the prefix
    name = re.sub(r"^(client name|client|company name|company|name)\s*[:\-–—]?\s+", "", name, flags=re.IGNORECASE).strip()

    # Step 1: Normalize Unicode characters to their closest ASCII representation
    try:
        cleaned_name = (
            unicodedata.normalize("NFKD", name)
            .encode("ascii", "ignore")
            .decode("utf-8")
        )
    except Exception:
        cleaned_name = name

    # Step 2: Remove job-related keywords and anything after them
    job_keywords = [
        "job title", "department", "location", "industry", "reporting to", "qualifications", "experience", "about ", "for more info", "with thanks", "virus-free"
    ]
    pattern = re.compile(r"(" + r"|".join([re.escape(k) for k in job_keywords]) + r")", re.IGNORECASE)
    match = pattern.search(cleaned_name)
    if match:
        cleaned_name = cleaned_name[:match.start()].strip()

    # Step 3: Clean up whitespace that might have been left
    cleaned_name = re.sub(r"\s+", " ", cleaned_name).strip()

    if name != cleaned_name:
        print(f"Cleaned company name from '{name}' to '{cleaned_name}'")

    return cleaned_name


def is_valid_job_order(job_data, require_company=True):
    """Validate job order data.
    
    Args:
        job_data: The job order data dict to validate
        require_company: If True, reject if company is "not specified". 
                        If False, allow "not specified" (company will be filled in later from email header)
    """
    if not job_data:
        print("[DEBUG] Rejected: job_data is None or empty")
        return False
    title = job_data.get("title", "").strip()
    company = job_data.get("company", "").strip()
    forbidden_titles = {"not specified", "qualifications required", "skills required", "requirements", "job requirements"}
    if not title or title.lower() in forbidden_titles:
        print(f"[DEBUG] Rejected: forbidden or invalid title: {title}")
        return False
    if require_company:
        if not company or company.lower() == "not specified":
            print(f"[DEBUG] Rejected: invalid company: {company}")
            return False
    # All other fields are optional
    return True


def guess_company_from_header(text):
    """A more robust heuristic to find a company name from the top of a document."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]

    ignore_list = [
        "key responsibilities",
        "technical skills",
        "qualifications",
        "experience",
        "resume",
        "cv",
        "mlops",
        "job description",
        "jd",
        "role",
        "position",
        "opening",
        "requirement",
        "profile",
        "responsibilities",
        "description",
    ]
    
    # Skip common email greetings and salutations
    greeting_patterns = [
        r"^hello\s+team",
        r"^hi\s+team",
        r"^dear\s+team",
        r"^good\s+(morning|afternoon|evening)",
        r"^greetings",
        r"^hi\s+all",
        r"^hello\s+all",
        r"^dear\s+all",
        r"^hey\s+team",
        r"^hi\s+everyone",
        r"^hello\s+everyone",
    ]
    
    for line in lines[:15]:
        if line.lower() in ignore_list or len(line) > 100:
            continue
        
        # Skip if it matches a greeting pattern
        is_greeting = False
        for pattern in greeting_patterns:
            if re.match(pattern, line, flags=re.IGNORECASE):
                is_greeting = True
                break
        if is_greeting:
            continue

        # Try to remove "Company:" prefixes - this is now a secondary check,
        # as the main cleaning happens in find_company_name.
        cleaned_line = re.sub(
            r"^(company|company name)\s*:\s*", "", line, flags=re.IGNORECASE
        ).strip()

        # Remove asterisks and other markdown/formatting characters
        cleaned_line = cleaned_line.replace("*", "").replace("_", "").replace("`", "").strip()

        potential_company = cleaned_line

        # Find the first occurrence of any job-related keyword.
        # The company name is likely what comes before it.
        title_keywords = [
            "engineer",
            "developer",
            "designer",
            "manager",
            "analyst",
            "specialist",
            "sr.",
            "jr.",
            "lead",
            "architect",
            "jd",
            "job description",
            "role category",
        ]

        first_keyword_pos = -1
        for keyword in title_keywords:
            pos = potential_company.lower().find(keyword)
            if pos != -1:
                if first_keyword_pos == -1 or pos < first_keyword_pos:
                    first_keyword_pos = pos

        if first_keyword_pos > 0:
            potential_company = potential_company[:first_keyword_pos].strip()

        # Final checks on the candidate company name
        words = potential_company.split()
        if not (1 <= len(words) <= 5):  # Allow slightly longer names
            continue

        if potential_company.islower():
            continue
        # Skip generic terms as company names
        if potential_company.strip().lower() in ignore_list:
            continue
        potential_company = potential_company.strip(" -:|*_`")
        if not potential_company:
            continue

        print(f"Heuristic guess for company name from header: '{potential_company}'")
        return potential_company

    return None


def find_company_name(
    job_company, attachment_text, subject, db_config, body_text=None, job_text=None
):
    import re

    # 0. PRIORITY: Search for company fields in body text FIRST, then attachment
    company_fields = [
        r"^(Company Name|Company|Client|Client Name|Client Details)\s*[:\-\u2013\u2014=]?\s*([^\n]+)",
        r"^([A-Za-z0-9 &\-]+):\s*(FTE|Contract|Full[- ]?time|Part[- ]?time|Permanent|C2H|Consultant|WFO|Remote|Hybrid)?"  # e.g. 'Beyondsoft: FTE'
    ]
    search_texts = []
    if body_text:
        search_texts.append(body_text)
    if attachment_text:
        search_texts.append(attachment_text)

    for text in search_texts:
        if not text:
            continue
        for pat in company_fields:
            for line in text.splitlines():
                m = re.match(pat, line.strip(), re.IGNORECASE)
                if m:
                    # Pattern 1 captures label in group(1) and value in group(2).
                    # Pattern 2 captures company in group(1) and optional type in group(2).
                    if len(m.groups()) >= 2 and (m.group(1) or "").strip().lower() in {
                        "company name", "company", "client", "client name", "client details"
                    }:
                        group_val = m.group(2)
                    else:
                        group_val = m.group(1)
                    if group_val:
                        company = group_val.strip()
                        if company and company.lower() != "not specified":
                            print(f"PRIORITY: Found company from field: {company}")
                            return clean_company_name(company)
        # 1. Trust the AI if it provides a reasonable name.
        if job_company and job_company.lower() != "not specified":
            if "mlops" in job_company.lower():
                print("AI found company containing 'MLOPS', likely a signature. Ignoring.")
            else:
                print(f"AI found company: {job_company}")
                return clean_company_name(job_company)
        # 1.5. If job_text is provided, look for a 'Client' field or line (legacy, now redundant)
        if job_text:
            client_match = re.search(
                r"^Client\s*[:\-\u2013\u2014=]\s*([\w .,&()/-]+)",
                job_text,
                re.MULTILINE | re.IGNORECASE,
            )
            if client_match:
                client_name = client_match.group(1).strip()
                if client_name and client_name.lower() != "not specified":
                    print(f"Found company from 'Client' field: {client_name}")
                    return clean_company_name(client_name)
        # 2. Use a heuristic to guess from the document header.
        if attachment_text:
            header_guess = guess_company_from_header(attachment_text)
            if header_guess:
                return clean_company_name(header_guess)
        # 3. If not in attachment, try heuristic on email body.
        if body_text:
            body_guess = guess_company_from_header(body_text)
            if body_guess:
                return clean_company_name(body_guess)
        # 4. If heuristics fail, search the document for known company names from the DB.
        conn = None
        try:
            conn = connect_db(db_config)
            if conn:
                cursor = conn.cursor(dictionary=True)
                cursor.execute("SELECT name FROM company")
                all_companies = [
                    row["name"] for row in cursor.fetchall() if row.get("name")
                ]
                cursor.close()
                # Search in attachment first
                if attachment_text:
                    text_to_search = " ".join(attachment_text.splitlines()[:20]).lower()
                    for company_name in all_companies:
                        if re.search(
                            r"\b" + re.escape(company_name.lower()) + r"\b", text_to_search
                        ):
                            print(f"DB search found company in attachment: {company_name}")
                            return clean_company_name(company_name)
                # Then search in body
                if body_text:
                    text_to_search = " ".join(body_text.splitlines()[:20]).lower()
                    for company_name in all_companies:
                        if re.search(
                            r"\b" + re.escape(company_name.lower()) + r"\b", text_to_search
                        ):
                            print(f"DB search found company in email body: {company_name}")
                            return clean_company_name(company_name)
        except Exception as e:
            print(f"Warning: Could not perform DB company search: {e}")
        finally:
            if conn and conn.is_connected():
                conn.close()
        # 5. As a last resort, try the email subject.
        subject_company = extract_company_from_subject(subject)
        if subject_company:  # No need to check for 'not specified' if it returns ''
            print(f"Found company in email subject: {subject_company}")
            return clean_company_name(subject_company)
        # 6. If all methods fail, return 'not specified'
        print(
            "Could not determine company name from any source. Returning 'not specified'."
        )
        return "not specified"
    # 1. Trust the AI if it provides a reasonable name.
    if job_company and job_company.lower() != "not specified":
        if "mlops" in job_company.lower():
            print("AI found company containing 'MLOPS', likely a signature. Ignoring.")
        else:
            print(f"AI found company: {job_company}")
            return clean_company_name(job_company)
    # 1.5. If job_text is provided, look for a 'Client' field or line (legacy, now redundant)
    if job_text:
        client_match = re.search(
            r"^Client\s*[:\-\u2013\u2014=]\s*([\w .,&()/-]+)",
            job_text,
            re.MULTILINE | re.IGNORECASE,
        )
        if client_match:
            client_name = client_match.group(1).strip()
            if client_name and client_name.lower() != "not specified":
                print(f"Found company from 'Client' field: {client_name}")
                return clean_company_name(client_name)
    # 2. Use a heuristic to guess from the document header.
    if attachment_text:
        header_guess = guess_company_from_header(attachment_text)
        if header_guess:
            return clean_company_name(header_guess)
    # 3. If not in attachment, try heuristic on email body.
    if body_text:
        body_guess = guess_company_from_header(body_text)
        if body_guess:
            return clean_company_name(body_guess)
    # 4. If heuristics fail, search the document for known company names from the DB.
    conn = None
    try:
        conn = connect_db(db_config)
        if conn:
            cursor = conn.cursor(dictionary=True)
            cursor.execute("SELECT name FROM company")
            all_companies = [
                row["name"] for row in cursor.fetchall() if row.get("name")
            ]
            cursor.close()
            # Search in attachment first
            if attachment_text:
                text_to_search = " ".join(attachment_text.splitlines()[:20]).lower()
                for company_name in all_companies:
                    if re.search(
                        r"\b" + re.escape(company_name.lower()) + r"\b", text_to_search
                    ):
                        print(f"DB search found company in attachment: {company_name}")
                        return clean_company_name(company_name)
            # Then search in body
            if body_text:
                text_to_search = " ".join(body_text.splitlines()[:20]).lower()
                for company_name in all_companies:
                    if re.search(
                        r"\b" + re.escape(company_name.lower()) + r"\b", text_to_search
                    ):
                        print(f"DB search found company in email body: {company_name}")
                        return clean_company_name(company_name)
    except Exception as e:
        print(f"Warning: Could not perform DB company search: {e}")
    finally:
        if conn and conn.is_connected():
            conn.close()
    # 5. As a last resort, try the email subject.
    subject_company = extract_company_from_subject(subject)
    if subject_company:  # No need to check for 'not specified' if it returns ''
        print(f"Found company in email subject: {subject_company}")
        return clean_company_name(subject_company)
    # 6. If all methods fail, return 'not specified'
    print(
        "Could not determine company name from any source. Returning 'not specified'."
    )
    return "not specified"


def fetch_owner_id(email, conn):
    """Get owner ID from email address."""
    try:
        # Extract email address from various formats like "Name" <email@example.com>
        import re

        email_match = re.search(r"<([^>]+)>", email)
        if email_match:
            email = email_match.group(1)
        else:
            # If no angle brackets, try to find anything that looks like an email
            email_match = re.search(r"[\w\.-]+@[\w\.-]+\.\w+", email)
            if email_match:
                email = email_match.group(0)

        print(f"Looking up owner ID for email: {email}")
        cursor = conn.cursor()

        # First try to find user with exact email match
        cursor.execute("SELECT user_id FROM user WHERE email = %s", (email,))
        result = cursor.fetchone()

        if result:
            user_id = result[0]
            print(f"Found owner ID: {user_id} for email: {email}")
            cursor.close()
            return user_id

        # If not found, try to find admin user as default
        cursor.execute("SELECT user_id FROM user WHERE access_level = 500 LIMIT 1")
        admin_result = cursor.fetchone()

        if admin_result:
            admin_id = admin_result[0]
            print(f"No owner found for email: {email}, using admin user ID: {admin_id}")
            cursor.close()
            return admin_id

        # If no admin found, use ID 1 as last resort
        print(f"No owner or admin found for email: {email}, using default owner ID: 1")
        cursor.close()
        return 1

    except Exception as e:
        print(f"Error fetching owner ID: {e}")
        return 1


def set_not_specified(d, keys):
    """Set default 'not specified' value for keys in a dictionary."""
    if d is None:
        d = {}
    for k in keys:
        # Use .get() to avoid KeyError if key doesn't exist
        if not d.get(k):
            d[k] = "not specified"


def normalize_company_name(name):
    """Standardize company names to avoid duplicates."""
    if not isinstance(name, str):
        return "not specified"

    cleaned_name = name.lower()

    # Remove punctuation that can separate words or be noise
    cleaned_name = re.sub(r"[/.,-]", " ", cleaned_name)
    
    # Normalize whitespace after punctuation removal
    cleaned_name = " ".join(cleaned_name.split()).strip()

    # List of suffixes to remove (order matters - remove longer phrases first)
    suffixes = [
        "private limited",
        "pvt ltd",
        "pvt. ltd.",
        "pvt.",
        "pvt",
        "ltd.",
        "ltd",
        "inc.",
        "inc",
        "llc",
        "corp.",
        "corp",
        "corporation",
        "solutions",
        "technologies",
        "technology",
        "services",
        "company",
    ]

    # Build a regex to remove these suffixes as whole words
    for suffix in suffixes:
        # Normalize spaces in the cleaned_name between each suffix removal
        cleaned_name = re.sub(r"\b" + re.escape(suffix) + r"\b", "", cleaned_name)
        cleaned_name = " ".join(cleaned_name.split()).strip()

    # Return the cleaned name, or a default if it's now empty
    return cleaned_name if cleaned_name else "not specified"


def get_or_create_company_id(company_data, conn, owner_id):
    """Get company ID if it exists (using fuzzy matching), otherwise create it."""
    original_name = company_data.get("name")
    if not original_name or original_name.lower() == "not specified":
        return None

    normalized_name = normalize_company_name(original_name)
    if not normalized_name:
        return None
    
    print(f"[DEBUG] Company matching: original='{original_name}', normalized='{normalized_name}'")

    cursor = None
    insert_cursor = None

    import difflib
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT company_id, name FROM company")
        all_companies = cursor.fetchall()

        # 0) Strong preference: exact (case-insensitive) match on the raw name
        for company in all_companies:
            db_company_name = company.get("name")
            if db_company_name and db_company_name.strip().lower() == original_name.strip().lower():
                print(f"[DEBUG] Exact name match (case-insensitive): '{original_name}' -> '{db_company_name}' (ID: {company['company_id']})")
                return company["company_id"]

        # 0.5) Next preference: exact match on normalized forms
        for company in all_companies:
            db_company_name = company.get("name")
            if not db_company_name:
                continue
            db_normalized = normalize_company_name(db_company_name)
            print(f"[DEBUG] Comparing normalized: '{normalized_name}' with DB '{db_company_name}' -> '{db_normalized}'")
            if db_normalized and db_normalized == normalized_name:
                print(f"[DEBUG] Exact normalized match: '{original_name}' ({normalized_name}) -> '{db_company_name}' (ID: {company['company_id']})")
                return company["company_id"]

        # 1) First try substring matching: if the shorter normalized name is a complete word in the longer one
        for company in all_companies:
            db_company_name = company.get("name")
            if not db_company_name:
                continue
            db_normalized = normalize_company_name(db_company_name)
            if not db_normalized:
                continue
            
            # Check if one is a substring of the other (as complete words, not partial)
            shorter = normalized_name if len(normalized_name) <= len(db_normalized) else db_normalized
            longer = db_normalized if len(normalized_name) <= len(db_normalized) else normalized_name
            
            # Check if shorter appears as a complete word in longer
            # Use word boundary regex to ensure complete word match
            if re.search(r'\b' + re.escape(shorter) + r'\b', longer):
                print(f"[DEBUG] Substring match found: '{original_name}' matches '{db_company_name}' (ID: {company['company_id']})")
                return company["company_id"]

        # 2) Use difflib for safer fuzzy matching (no aggressive prefix auto-match)
        best_match = None
        best_score = 0
        for company in all_companies:
            db_company_name = company.get("name")
            if not db_company_name:
                continue
            db_normalized = normalize_company_name(db_company_name)
            if not db_normalized:
                continue
            # Require that first token matches to avoid mapping 'Deloitte' -> 'Deloitte Team Lease'
            first_token_a = normalized_name.split()[0] if normalized_name.split() else ""
            first_token_b = db_normalized.split()[0] if db_normalized.split() else ""
            if first_token_a and first_token_a == first_token_b:
                similarity = difflib.SequenceMatcher(None, normalized_name, db_normalized).ratio()
                if similarity > best_score and similarity >= 0.80:  # Lower to 80% for better fuzzy matching
                    best_score = similarity
                    best_match = company

        if best_match:
            print(
                f"Fuzzy match (prefix-biased) found: '{original_name}' -> '{best_match['name']}' (similarity: {best_score:.2f}, ID: {best_match['company_id']})"
            )
            return best_match["company_id"]

        print(f"No fuzzy or substring match found for '{original_name}'. Creating new company.")

        insert_cursor = conn.cursor()
        insert_query = """
            INSERT INTO company (name, owner, date_created, date_modified, site_id)
            VALUES (%s, %s, NOW(), NOW(), 1)
        """
        insert_cursor.execute(insert_query, (original_name, owner_id))
        company_id = insert_cursor.lastrowid
        # This commit is for the company only. It's a trade-off for simplicity.
        conn.commit()
        print(f"Successfully created company '{original_name}' with ID: {company_id}")
        return company_id

    except mysql.connector.Error as e:
        print(f"Database error in get_or_create_company_id: {e}")
        conn.rollback()
        raise
    finally:
        if cursor:
            cursor.close()
        if insert_cursor:
            insert_cursor.close()


def calculate_md5sum(file_path):
    """Calculate the MD5 sum of a file."""
    hash_md5 = hashlib.md5()
    with open(file_path, "rb") as file:
        while True:
            data = file.read(65536)
            if not data:
                break
            hash_md5.update(data)
    return hash_md5.hexdigest()


def _safe_truncate(value: str, max_len: int) -> str:
    try:
        if value is None:
            return ""
        s = str(value)
        return s[:max_len]
    except Exception:
        return ""


def _normalize_job_title(raw_title: str) -> str:
    if not raw_title:
        return "not specified"
    title = str(raw_title)
    # Decode HTML entities first (e.g., &amp; -> &, &lt; -> <, etc.)
    title = html.unescape(title)
    # Remove signature indicators and everything after
    signature_cues = ["Best regards", "Regards", "Thanks", "Thank you", "Cheers", "--"]
    for cue in signature_cues:
        idx = title.lower().find(cue.lower())
        if idx != -1:
            title = title[:idx]
            break
    # Collapse whitespace and newlines
    title = re.sub(r"\s+", " ", title).strip()
    # Remove common artifacts (emails, urls, phones)
    title = re.sub(r"[\w\.-]+@[\w\.-]+", "", title)
    title = re.sub(r"https?://\S+", "", title)
    title = re.sub(r"\+?\d[\d \-()]{6,}", "", title)
    title = re.sub(r"\s+", " ", title).strip()
    # Final truncate to 255
    return _safe_truncate(title, 255)


def insert_joborder(job, db_config, owner_id):
    """Insert job order into database, managing its own connection. Returns True on success, False on failure."""
    conn = None
    try:
        conn = connect_db(db_config)
        if not conn:
            print("ERROR: Failed to connect to database for job order insertion.")
            return False

        # Always use the company name exactly as provided by the LLM output (no cleaning, no fallback)
        company_name = job.get("company", None)
        if not company_name or company_name.strip().lower() == "not specified":
            print("[ERROR] LLM output missing company name. Skipping insert.")
            return False
        company_data = {"name": company_name}
        company_id = get_or_create_company_id(company_data, conn, owner_id)
        if not company_id:
            print("Could not determine company_id for job order. Skipping insert.")
            return False

        # Parse location into city/state (strip parenthetical notes like "(Work from Office ...)")
        location = (job.get("location") or "").strip()
        
        # Remove pipe-separated suffixes like "| US", "| Remote", etc.
        if "|" in location:
            location = location.split("|")[0].strip()
        
        # Remove ALL parenthetical content (handle nested parens by taking text before first '(')
        if "(" in location:
            location_clean = location.split("(")[0].strip()
        else:
            location_clean = location
        city, state = ("", "")
        if "," in location_clean:
            parts = [p.strip() for p in location_clean.split(",", 1)]
            city = parts[0]
            state = parts[1] if len(parts) > 1 else ""
        else:
            city = location_clean if location_clean and location_clean.lower() != "not specified" else ""
        
        # Auto-fill state from city if state is missing
        if city and (not state or state.lower() == "not specified" or state == ""):
            print(f"[DEBUG] Attempting to auto-fill state for city: '{city}'")
            try:
                import csv
                from pathlib import Path
                
                # Construct absolute path
                script_dir = Path(__file__).parent
                csv_path = script_dir / 'config' / 'city_state_map.csv'
                
                print(f"[DEBUG] Looking for CSV at: {csv_path}")
                print(f"[DEBUG] CSV exists: {csv_path.exists()}")
                
                city_state_map = {}
                if csv_path.exists():
                    with csv_path.open(encoding="utf-8") as fh:
                        reader = csv.DictReader(fh)
                        for r in reader:
                            c = (r.get("city") or "").strip().lower()
                            s = (r.get("state") or "").strip()
                            if c and s:
                                city_state_map[c] = s
                    print(f"[DEBUG] Loaded {len(city_state_map)} cities from CSV")
                else:
                    print(f"[WARN] City-state CSV not found at {csv_path}")
                
                city_lc = city.lower()
                if city_lc in city_state_map:
                    state = city_state_map[city_lc]
                    print(f"[SUCCESS] Auto-filled state from CSV: {city} -> {state}")
                else:
                    print(f"[DEBUG] City '{city}' not found in CSV, trying LLM fallback...")
                    inferred_state = infer_state_for_city(city)
                    if inferred_state:
                        state = inferred_state
                        print(f"[SUCCESS] LLM-inferred state: {city} -> {state}")
                    else:
                        print(f"[WARN] Could not determine a valid state for '{city}' - will use 'not specified'.")
            except Exception as e:
                print(f"[ERROR] Could not auto-fill state for city {city}: {e}")
                import traceback
                traceback.print_exc()
        
        # Ensure state is not empty string (use "not specified" as fallback)
        if not state or state.strip() == "":
            state = "not specified"
            print(f"[INFO] State empty after all attempts, using 'not specified'")
        
        # Truncate to safe lengths (city column is typically 64 chars in ATS DB)
        city = _safe_truncate(city, 64)
        state = _safe_truncate(state, 50)


        # Start date handling (YYYY-MM-DD) else NULL
        start_date_str = (job.get("start_date") or "").strip()
        start_date_for_db = None
        if start_date_str and start_date_str.lower() != "not specified":
            try:
                datetime.datetime.strptime(start_date_str, "%Y-%m-%d")
                start_date_for_db = start_date_str
            except ValueError:
                print(
                    f"Warning: start_date '{start_date_str}' is not in YYYY-MM-DD format. Setting to NULL."
                )

        # Job type mapping
        extracted_type = (job.get("type") or "").lower()
        job_type_for_db = "H"  # Default
        job_type_mapping = {
            "full-time": "H",
            "full time": "H",
            "contract": "C",
            "part-time": "P",
            "part time": "P",
            "temporary": "T",
        }
        for type_name, type_code in job_type_mapping.items():
            if type_name in extracted_type:
                job_type_for_db = type_code
                break
        if (
            "consultant" in extracted_type
            or "freelancer" in extracted_type
            or "free lancer" in extracted_type
        ):
            job_type_for_db = "FL"
        elif "contract" in extracted_type:
            job_type_for_db = "C"

        # Defaults for optional fields
        job.setdefault("description", "")
        job["status"] = "Active"  # Always force Active for new jobs
        job.setdefault("experience", "not specified")
        job.setdefault("key_skills", [])
        job.setdefault("Q & A", [])

        now = datetime.datetime.now()
        cursor = conn.cursor()

        # Normalize and truncate title
        safe_title = _normalize_job_title(job.get("title", "not specified"))
        print(f"[DEBUG] Title normalization: '{job.get('title')}' -> '{safe_title}'")

        # Determine if recruiter column exists
        recruiter_column_exists = False
        try:
            cursor.execute("SHOW COLUMNS FROM joborder LIKE 'recruiter'")
            recruiter_column_exists = cursor.fetchone() is not None
        except Exception as _:
            recruiter_column_exists = False

        # Log recruiter/owner/duration info
        recruiter = owner_id
        print(
            f"[INFO] Inserting job order: title={safe_title}, company={company_name}, recruiter={recruiter}, owner={owner_id}, duration=60 days"
        )

        # Ensure description is formatted for ATS (convert newlines to <br> for HTML rendering)
        def _format_description_for_ats(desc: str) -> str:
            if not isinstance(desc, str):
                return ""
            # If content already contains HTML tags, keep as-is
            if "<br" in desc.lower() or "<p" in desc.lower() or "<ul" in desc.lower():
                return desc
            # Convert Unix/Windows line breaks to HTML line breaks
            return desc.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>")

        formatted_description = _format_description_for_ats(job.get("description", ""))

        # Build dynamic INSERT with duration column and optional recruiter
        columns = [
            "title",
            "type",
            "status",
            "city",
            "state",
            "description",
            "duration",
            "start_date",
            "date_created",
            "date_modified",
            "entered_by",
            "site_id",
            "is_hot",
            "public",
            "company_id",
            "owner",
        ]
        values = [
            safe_title,
            job_type_for_db,
            "Active",  # Enforce 'Active' status (override any extracted 'Open')
            city,
            state,
            formatted_description,
            60,
            start_date_for_db,
            now,
            now,
            owner_id,
            1,
            0,
            1,
            company_id,
            owner_id,
        ]
        if recruiter_column_exists:
            columns.append("recruiter")
            values.append(owner_id)
        columns.extend(["openings", "openings_available"])
        values.extend([1, 1])

        placeholders = ", ".join(["%s"] * len(values))
        sql = f"INSERT INTO joborder ({', '.join(columns)}) VALUES ({placeholders})"
        cursor.execute(sql, tuple(values))
        joborder_id = cursor.lastrowid
        print(f"Successfully inserted job order with ID: {joborder_id}")

        # Insert extra fields
        # Experience
        experience_value = ""
        experience_obj = job.get("experience")
        if isinstance(experience_obj, dict):
            parts = []
            if "key_responsibilities" in experience_obj:
                parts.append(
                    "Key Responsibilities:\n- "
                    + "\n- ".join(experience_obj["key_responsibilities"])
                )
            quals = experience_obj.get("qualifications")
            if isinstance(quals, dict):
                if "experience" in quals:
                    parts.append(quals["experience"])
                if "skills" in quals:
                    parts.append("\nSkills:\n- " + "\n- ".join(quals["skills"]))
                if "preferred_experience" in quals:
                    parts.append(
                        "\nPreferred Experience:\n- "
                        + "\n- ".join(quals["preferred_experience"])
                    )
            experience_value = "\n\n".join(parts)
        elif experience_obj and str(experience_obj).lower() != "not specified":
            experience_value = str(experience_obj)
        if experience_value:
            cursor.execute(
                "INSERT INTO extra_field (data_item_id, field_name, value, data_item_type, site_id) VALUES (%s, 'Experience', %s, 400, 1)",
                (joborder_id, experience_value),
            )

        # Key Skills
        if isinstance(job.get("key_skills"), list) and job["key_skills"]:
            skills_string = ", ".join([s for s in job["key_skills"] if s])
            if skills_string:
                cursor.execute(
                    "INSERT INTO extra_field (data_item_id, field_name, value, data_item_type, site_id) VALUES (%s, 'Key Skills', %s, 400, 1)",
                    (joborder_id, skills_string),
                )

        # Q & A
        print(f"[DEBUG] Q & A value type: {type(job.get('Q & A'))}, is list: {isinstance(job.get('Q & A'), list)}")
        if job.get("Q & A"):
            print(f"[DEBUG] Q & A content: {job.get('Q & A')[:2] if isinstance(job.get('Q & A'), list) else 'Not a list'}")
        
        if isinstance(job.get("Q & A"), list) and job["Q & A"]:
            qa_parts = []
            for i, qa in enumerate(job["Q & A"]):
                if isinstance(qa, dict) and "question" in qa and "answer" in qa:
                    qa_parts.append(
                        f"{i+1}. Question: {qa['question']}\n   Answer: {qa['answer']}"
                    )
            qa_string = "\n\n".join(qa_parts)
            print(f"[DEBUG] Formatted Q&A string ({len(qa_string)} chars): {qa_string[:200]}...")
            if qa_string:
                print(f"[DEBUG] Inserting Q&A into extra_field table for joborder_id={joborder_id}")
                cursor.execute(
                    "INSERT INTO extra_field (data_item_id, field_name, value, data_item_type, site_id) VALUES (%s, 'Q & A', %s, 400, 1)",
                    (joborder_id, qa_string),
                )
                print(f"[SUCCESS] Q&A inserted successfully with {len(qa_parts)} questions")
            else:
                print("[WARN] Q&A string is empty after formatting")
        else:
            print("[WARN] No Q & A data to insert (not a list or empty)")

        # If recruiter column doesn't exist, store recruiter info as extra_field
        if not recruiter_column_exists:
            cursor.execute(
                "INSERT INTO extra_field (data_item_id, field_name, value, data_item_type, site_id) VALUES (%s, 'Recruiter', %s, 400, 1)",
                (joborder_id, str(owner_id)),
            )

        # Source
        cursor.execute(
            "INSERT INTO extra_field (data_item_id, field_name, value, data_item_type, site_id) VALUES (%s, 'Source', %s, 400, 1)",
            (joborder_id, "Job Parser"),
        )

        conn.commit()
        print("\n=== Job order and extra fields committed successfully. ===")
        return True

    except mysql.connector.Error as e:
        print(
            f"\n--- Database Error during job insertion. Rolling back job order. Error: {e} ---"
        )
        if conn:
            conn.rollback()
        return False
    finally:
        if conn and conn.is_connected():
            conn.close()


def extract_joborders_from_html_table(html):
    if not BeautifulSoup:
        print("BeautifulSoup is not installed. Cannot parse HTML tables.")
        return []
    soup = BeautifulSoup(html, "html.parser")
    tables = soup.find_all("table")
    joborders = []
    for table in tables:
        headers = []
        header_row = table.find("tr")
        if not header_row:
            continue
        for th in header_row.find_all(["th", "td"]):
            headers.append(th.get_text(strip=True))
        for row in table.find_all("tr")[1:]:
            cells = row.find_all(["td", "th"])
            if len(cells) != len(headers):
                continue
            row_data = collections.OrderedDict()
            company_val = None
            for i in range(len(headers)):
                header_lower = headers[i].lower()
                cell_val = cells[i].get_text(strip=True)
                if header_lower in [
                    "company name",
                    "company",
                    "client",
                    "client name",
                    "client details",
                ]:
                    company_val = cell_val
                if header_lower in ["jd", "description"]:
                    cell_html = str(cells[i])
                    cell_soup = BeautifulSoup(cell_html, "html.parser")
                    for br in cell_soup.find_all("br"):
                        br.replace_with("\n")
                    for li in cell_soup.find_all("li"):
                        li.insert_before("• ")
                        li.insert_after("\n")
                    text = cell_soup.get_text(separator="", strip=True)
                    row_data[headers[i]] = text
                else:
                    row_data[headers[i]] = cell_val
            if company_val:
                row_data["__extracted_company"] = company_val
            joborders.append(row_data)
    return joborders


def extract_joborders_from_text_table(text):
    lines = [l for l in text.splitlines() if l.strip()]
    header_idx = None
    for i, line in enumerate(lines):
        if "FG JP ID" in line and "Skill" in line and "JD" in line:
            header_idx = i
            break
    if header_idx is None:
        return []
    headers = [h.strip() for h in lines[header_idx].split() if h.strip()]
    joborders = []
    current_row = collections.OrderedDict()
    company_idx = None
    for idx, h in enumerate(headers):
        if h.lower() in [
            "company name",
            "company",
            "client",
            "client name",
            "client details",
        ]:
            company_idx = idx
    for line in lines[header_idx + 1 :]:
        if not line.strip() or line.strip().startswith("---"):
            continue
        if line.startswith("DLTJP") or (
            line.split() and line.split()[0].startswith("DLTJP")
        ):
            if current_row:
                joborders.append(current_row)
            cols = [c.strip() for c in line.split("  ") if c.strip()]
            current_row = collections.OrderedDict()
            for i in range(len(headers)):
                current_row[headers[i]] = cols[i] if i < len(cols) else ""
            if company_idx is not None and len(cols) > company_idx:
                current_row["__extracted_company"] = cols[company_idx]
        else:
            for h in headers:
                if h.lower() in ["jd", "description"]:
                    current_row[h] = (current_row.get(h, "") + "\n" + line).strip()
    if current_row:
        joborders.append(current_row)
    return joborders


def extract_company_from_subject(subject):
    # Try to extract a company name from the subject using a simple heuristic
    # e.g., look for words after 'at', 'for', 'from', or before 'JD', 'Job', etc.
    import re

    # Try patterns like: 'JD for <Company>', 'Job at <Company>', etc.
    # These patterns look for a company name following specific keywords.
    patterns = [
        r"for ([\w &.-]+)",
        r"at ([\w &.-]+)",
        r"from ([\w &.-]+)",
        r"opening[s]? ([\w &.-]+)",
        r"position[s]? ([\w &.-]+)",
        r"with ([\w &.-]+)",
    ]
    for pat in patterns:
        m = re.search(pat, subject, re.IGNORECASE)
        if m:
            company = m.group(1).strip(" -:|")
            # Remove trailing words like 'JD', 'Job', etc. that are not part of a name
            company = re.split(
                r"\b(JD|Job|Opening|Position)\b", company, flags=re.IGNORECASE
            )[0].strip()
            # Added check to avoid generic terms
            if company and company.lower() not in [
                "engineering team",
                "the team",
                "my team",
            ]:
                return company

    # The previous fallback logic was too aggressive and has been removed.
    return ""


def generate_interview_questions(key_skills, job_description=None):
    import json

    if not key_skills:
        key_skills = []
    
    print(f"[DEBUG] generate_interview_questions called with {len(key_skills)} skills")
    
    # Create individual question prompts for each skill to ensure we get 5 questions
    skill_list = key_skills[:5] if key_skills else ['the role']
    while len(skill_list) < 5:
        skill_list.append(skill_list[0] if skill_list else 'general skills')
    
    prompt = f"""Generate 5 technical interview questions with answers. Return as a JSON array with 5 objects.

Key Skills: {', '.join(key_skills)}
Job Description: {(job_description or '')[:500]}

REQUIRED: Return EXACTLY 5 question/answer pairs in this JSON array format:
[
  {{\"question\": \"Question 1 about {skill_list[0]}?\", \"answer\": \"Expected answer 1\"}},
  {{\"question\": \"Question 2 about {skill_list[1]}?\", \"answer\": \"Expected answer 2\"}},
  {{\"question\": \"Question 3 about {skill_list[2]}?\", \"answer\": \"Expected answer 3\"}},
  {{\"question\": \"Question 4 about {skill_list[3]}?\", \"answer\": \"Expected answer 4\"}},
  {{\"question\": \"Question 5 about {skill_list[4]}?\", \"answer\": \"Expected answer 5\"}}
]

Return ONLY the JSON array above with 5 question/answer objects, no other text.
"""

    def _extract_first_json_array(payload: str):
        """Balanced-bracket array extraction (robust to literal ']' chars
        inside answer text, unlike a non-greedy regex)."""
        start = payload.find("[")
        if start == -1:
            return None
        depth = 0
        in_string = False
        escaped = False
        for i in range(start, len(payload)):
            ch = payload[i]
            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
                continue
            if ch == '"':
                in_string = True
            elif ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    return payload[start:i + 1]
        return None

    def _normalize_qa_list(raw_questions):
        """Accept a list of dicts with question/answer keys in any case,
        keep only the valid entries instead of discarding the whole batch
        if one entry is malformed."""
        valid = []
        if not isinstance(raw_questions, list):
            return valid
        for q in raw_questions:
            if not isinstance(q, dict):
                continue
            # Case-insensitive key lookup ("Question"/"question", "Answer"/"answer")
            lower_map = {str(k).strip().lower(): v for k, v in q.items()}
            question = lower_map.get("question")
            answer = lower_map.get("answer")
            if question and answer:
                valid.append({"question": str(question).strip(), "answer": str(answer).strip()})
        return valid

    parsed_questions = []
    try:
        llm = _ensure_llm_initialized()
        response = llm.invoke(prompt)
        # Clean up LLM output: robustly extract the first JSON array
        if response:
            response = response.strip()
            # Remove code block markers
            if response.startswith("```json"):
                response = response[7:].strip()
            if response.startswith("```"):
                response = response[3:].strip()
            if response.endswith("```"):
                response = response[:-3].strip()
            extracted = _extract_first_json_array(response)
            if extracted:
                response = extracted
        # Try to parse as JSON
        try:
            questions = json.loads(response)
            # Handle if LLM returned a single dict instead of a list
            if isinstance(questions, dict) and "question" in questions and "answer" in questions:
                print(f"[DEBUG] LLM returned single Q&A object, wrapping in array")
                questions = [questions]

            parsed_questions = _normalize_qa_list(questions)
            if parsed_questions:
                print(f"[SUCCESS] Parsed {len(parsed_questions)}/{len(questions) if isinstance(questions, list) else '?'} valid Q&A pairs from LLM response")
                if len(parsed_questions) < (len(questions) if isinstance(questions, list) else 0):
                    print(f"[WARN] {(len(questions) if isinstance(questions, list) else 0) - len(parsed_questions)} Q&A entries were malformed and dropped, keeping the rest")
            else:
                print(
                    "[WARN] LLM Q&A output had no valid question/answer objects."
                )
                print(f"[DEBUG] Questions type: {type(questions)}, content: {questions}")
        except Exception as e:
            print(
                f"Warning: JSON decode failed for interview questions. Error: {e}\nProcessed text was: {response}"
            )
    except Exception as e:
        print(f"[ERROR] Failed to generate interview questions: {e}")

    if parsed_questions:
        return parsed_questions

    # Fallback: LLM produced nothing usable. Generate one generic question per
    # available skill (up to 5) instead of just a single question, so we still
    # get useful Q&A coverage when the LLM is down or misbehaving.
    fallback_q = []
    if key_skills:
        for skill in key_skills[:5]:
            fallback_q.append(
                {
                    "question": f"What experience do you have with {skill}?",
                    "answer": f"The candidate should have hands-on experience with {skill}.",
                }
            )
    elif job_description:
        fallback_q.append(
            {
                "question": f"Can you summarize your experience relevant to this job?",
                "answer": f"The candidate should be able to relate their experience to the job description.",
            }
        )
    return fallback_q


def get_config(organization):
    """Get configuration for a given organization."""
    if organization == "screatives":
        return {
            "imap_server": "imap.gmail.com",
            "email_user": "requirements@mlopssol.com",
            "email_pass": "ykeh ttqh xtvl panb",  # App Password
        }
    if organization == "mlops":
        return {
            "imap_server": "imap.gmail.com",
            "email_user": "mlopssol@gmail.com",
            "email_pass": "zoyw jmjk cbvw wxqj",  # App Password
        }
    return None


def fetch_unseen_emails(config):
    """Fetch all unseen emails from the server and return a list of message objects."""
    if not config:
        print("Configuration is missing.")
        return []
    try:
        imap = imaplib.IMAP4_SSL(config["imap_server"])
        imap.login(config["email_user"], config["email_pass"])
        imap.select("inbox")

        status, messages = imap.search(None, "UNSEEN")
        if status != "OK":
            print("Error searching for unseen emails.")
            imap.logout()
            return []

        email_uids = messages[0].split()
        if not email_uids:
            return []

        fetched_emails = []
        for uid in email_uids:
            _, msg_data = imap.fetch(uid, "(RFC822)")
            for response_part in msg_data:
                if isinstance(response_part, tuple):
                    message = email.message_from_bytes(response_part[1])
                    fetched_emails.append({"uid": uid, "message": message})

        imap.logout()
        return fetched_emails
    except Exception as e:
        print(f"Error fetching emails: {e}")
        return []


def mark_email_as_read(uid, config):
    """Mark an email as read (SEEN) using its UID."""
    try:
        imap = imaplib.IMAP4_SSL(config["imap_server"])
        imap.login(config["email_user"], config["email_pass"])
        imap.select("inbox")
        imap.store(uid, "+FLAGS", "\\Seen")
        imap.logout()
    except Exception as e:
        print(f"Error marking email UID {uid} as read: {e}")


def mark_email_as_unread(uid, config):
    """Mark an email as unread (remove SEEN flag) using its UID."""
    try:
        imap = imaplib.IMAP4_SSL(config["imap_server"])
        imap.login(config["email_user"], config["email_pass"])
        imap.select("inbox")
        imap.store(uid, "-FLAGS", "\\Seen")
        imap.logout()
    except Exception as e:
        print(f"Error marking email UID {uid} as unread: {e}")


def clean_html_content(html_content):
    """Clean HTML to extract readable text with preserved formatting."""
    if not BeautifulSoup or not html_content:
        return ""

    soup = BeautifulSoup(html_content, "html.parser")
    
    # Remove unwanted elements
    for element in soup(["script", "style", "head", "title", "meta", "[document]"]):
        element.decompose()

    # Convert HTML breaks and paragraphs to newlines for better readability
    for br in soup.find_all("br"):
        br.replace_with("\n")
    
    for p in soup.find_all("p"):
        p.insert_before("\n")
        p.insert_after("\n")
    
    # Convert list items to bullet points
    for li in soup.find_all("li"):
        li.insert_before("\n• ")
    
    # Convert div elements to add spacing
    for div in soup.find_all("div"):
        div.insert_after("\n")

    text = soup.get_text(separator=" ", strip=False)

    # Normalize unicode whitespace variants (NBSP, zero-width space, etc.) to
    # regular ASCII spaces. HTML signatures commonly use "&nbsp;" for spacing,
    # which BeautifulSoup preserves as a raw U+00A0 character rather than
    # converting it to a plain space - and that silently breaks every
    # downstream substring/regex check that expects a normal space (e.g.
    # "best regards" in line.lower() will NOT match "best\xa0regards"),
    # letting signature blocks and other content slip straight past
    # detection undetected.
    text = text.translate(str.maketrans({
        "\xa0": " ",    # non-breaking space (&nbsp;)
        "\u200b": "",   # zero-width space
        "\u200c": "",   # zero-width non-joiner
        "\u200d": "",   # zero-width joiner
        "\u2007": " ",  # figure space
        "\u2060": "",   # word joiner
        "\ufeff": "",   # BOM / zero-width no-break space
    }))
    
    # Clean up excessive whitespace while preserving paragraph breaks
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            lines.append(stripped)
        else:
            lines.append("")  # Preserve blank lines for paragraph separation
    
    # Collapse excessive blank lines (more than 2 in a row)
    result = []
    blank_count = 0
    for line in lines:
        if not line:
            blank_count += 1
            if blank_count <= 2:
                result.append(line)
        else:
            blank_count = 0
            result.append(line)
    
    return "\n".join(result).strip()


def preprocess_job_text(text):
    """Preprocess job text to make it more structured for LLM parsing."""
    # Replace asterisks and colons with section headers
    text = text.replace("*Job Description:*", "\nJob Description:\n")
    text = text.replace("*Key Skills*", "\nKey Skills:\n")
    text = text.replace("*Primary Skills*", "\nPrimary Skills:\n")
    text = text.replace("*Secondary Skills*", "\nSecondary Skills:\n")
    text = text.replace("*Skills*", "\nSkills:\n")
    text = text.replace("*Experience *", "\nExperience:\n")
    text = text.replace("*Level*", "\nLevel:\n")
    text = text.replace("*Positions*", "\nPositions:\n")
    text = text.replace("*Location*", "\nLocation:\n")
    text = text.replace("*Shift  Time*", "\nShift Time:\n")
    text = text.replace("*Work Mode*", "\nWork Mode:\n")
    text = text.replace("*Conversion*", "\nConversion:\n")
    text = text.replace("*JP ID*", "\nJP ID:\n")
    # Additional common job posting patterns
    text = text.replace("Job Title:", "\nJob Title:\n")
    text = text.replace("Position:", "\nPosition:\n")
    text = text.replace("Role:", "\nRole:\n")
    text = text.replace("Requirements:", "\nRequirements:\n")
    text = text.replace("Qualifications:", "\nQualifications:\n")
    text = text.replace("Responsibilities:", "\nResponsibilities:\n")
    text = text.replace("Duties:", "\nDuties:\n")
    # Continue normalizing additional common headers
    text = text.replace("Job Type:", "\nJob Type:\n")
    text = text.replace("Employment Type:", "\nEmployment Type:\n")
    text = text.replace("Work Location:", "\nWork Location:\n")
    text = text.replace("Remote:", "\nRemote:\n")
    text = text.replace("Salary:", "\nSalary:\n")
    text = text.replace("Compensation:", "\nCompensation:\n")
    text = text.replace("Benefits:", "\nBenefits:\n")
    text = text.replace("Duration:", "\nDuration:\n")
    text = text.replace("Contract Length:", "\nContract Length:\n")
    text = text.replace("Start Date:", "\nStart Date:\n")
    text = text.replace("Immediate Start:", "\nImmediate Start:\n")

    # Handle common email signatures and remove them
    signature_indicators = [
        "Best regards",
        "Regards",
        "Sincerely",
        "Thanks",
        "Thank you",
        "Best",
        "Cheers",
        "Kind regards",
        "Yours truly",
        "Respectfully",
        "Phone:",
        "Email:",
        "Web:",
        "Website:",
        "LinkedIn:",
        "Twitter:",
        "Sent from my iPhone",
        "Sent from my iPad",
        "Sent from my mobile",
        "This email was sent from",
        "Please consider the environment",
        "Confidentiality Notice",
        "Disclaimer:",
        "Privacy Policy",
    ]

    lines = text.splitlines()
    cleaned_lines = []
    in_signature = False

    for line in lines:
        line = line.strip()
        if not line:
            continue

        # Check if we've hit a signature
        if any(indicator.lower() in line.lower() for indicator in signature_indicators):
            in_signature = True
            continue

        # Skip signature lines
        if in_signature:
            continue

        # Remove extra asterisks
        line = line.replace("*", "")

        # Clean up common email artifacts
        line = line.replace(">", "")  # Remove quote markers
        line = line.replace("|", " ")  # Replace pipe separators with spaces

        if line:
            cleaned_lines.append(line)

    # Join lines and clean up extra whitespace
    result = "\n".join(cleaned_lines)
    result = re.sub(r"\n\s*\n\s*\n", "\n\n", result)  # Remove excessive blank lines
    result = re.sub(r" +", " ", result)  # Normalize spaces

    return result.strip()


_LEADING_METADATA_LABELS_RE = re.compile(
    r"^\s*(client\s*name|client|company\s*name|company|position\s*name|position|"
    r"title|job\s*title|role|designation|location|experience|ctc|salary|budget|"
    r"notice\s*period|interview\s*process|duration|job\s*type|employment\s*type)"
    r"\s*[:\-]",
    re.IGNORECASE,
)

_JD_NARRATIVE_START_RE = re.compile(
    r"\b(About (?:the )?Role|About (?:the )?Company|About Us|Job Overview|Overview|"
    r"Job Description|Description|Roles?\s*(?:and|&)\s*Responsibilities|Responsibilities|"
    r"Key Responsibilities|What You Will Do|Who We Are|Position Summary|Summary)\b\s*[:\-]?\s*",
    re.IGNORECASE,
)


def isolate_jd_narrative(raw_text):
    """Return the literal JD narrative text from a raw email/section body,
    with leading "Label: value" metadata fields skipped where possible.

    This is intentionally NOT an LLM call and NEVER rewrites, summarizes, or
    paraphrases anything - it only finds where the metadata header block
    ends and slices the original text from there. Guarantees the returned
    text is 100% grounded in what the sender actually wrote (no hallucination
    risk), at the cost of sometimes leaving a metadata line or two in if the
    email doesn't use a recognizable narrative-start heading.
    """
    if not raw_text:
        return raw_text

    text = raw_text.strip()

    # Step 1: find the first recognizable narrative-start heading and slice
    # from there. This must run BEFORE the line-based stripping below,
    # because some emails run a metadata label straight into the JD narrative
    # on one physical line with no newline (e.g. "Location: X Experience: Y
    # About the Role We are looking for..."). Handle that case first so we
    # never risk treating a 500-character blob "line" as pure metadata.
    marker = _JD_NARRATIVE_START_RE.search(text)
    if marker and marker.start() < 400:
        text = text[marker.start():].strip()

    # Step 2: drop any still-leading "Label: value" lines that are genuinely
    # short standalone metadata lines (guard against eating a long blob line
    # that merely *starts* with a label but also contains real JD content).
    lines = text.splitlines()
    idx = 0
    while idx < len(lines):
        line = lines[idx].strip()
        if not line:
            idx += 1
            continue
        if _LEADING_METADATA_LABELS_RE.match(line) and len(line) < 150:
            idx += 1
            continue
        break
    if idx > 0:
        text = "\n".join(lines[idx:]).strip()

    return text.strip() if text else raw_text.strip()


# Fields the ATS already stores in their own dedicated columns, so they don't
# need to be repeated inside the free-text description. Matches "Label:" or
# "Label-" wherever it appears (not just at the very start of the text).
_REDUNDANT_METADATA_LABELS = (
    r"Job\s*Title|Title|Position\s*Name|Position|Client\s*Name|Client|Company\s*Name|Company|"
    r"Location|Years?\s*of\s*Exp(?:erience)?|Total\s*Exp(?:erience)?|Relevant\s*Exp(?:erience)?|"
    r"Experience|Exp|YOE|CTC|Salary|Budget|Package|"
    r"Primary\s*Skill(?:s)?(?:\s+Required(?:\s+for\s+the\s+Role)?)?|Positions?|No\.?\s*of\s*Positions?"
)


def strip_redundant_metadata_fields(text):
    """Remove embedded 'Label: value' fields (Title/Company/Client/Location/
    Experience/CTC/Salary/Budget) from anywhere in the description text -
    these are already captured in their own ATS columns and don't need to be
    repeated in the JD body. Only the label+value span itself is removed;
    every other word of the JD narrative is left untouched (no rewriting).

    The whitespace between a label and its separator is restricted to
    same-line whitespace ([ \\t]*, not \\s*) on purpose: \\s* would also match
    a newline, letting a label word that happens to appear at the end of one
    bullet (e.g. "...industry experience") reach across the line break and
    treat the NEXT bullet's own "-" marker as if it were this label's
    separator - silently deleting content across bullets in a hyphen-
    bulleted list. Same reasoning applies to the stop-labels lookahead.
    """
    if not text:
        return text

    pattern = (
        rf"\b(?:{_REDUNDANT_METADATA_LABELS})[ \t]*[:\-]\s*.{{1,80}}?"
        rf"(?=\n|(?:{JD_FIELD_STOP_LABELS})[ \t]*[:\-]|[.!?](?:\s|$)|$)"
    )
    cleaned = re.sub(pattern, "", text, flags=re.IGNORECASE)

    # Tidy up whitespace left behind by the removals.
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n[ \t]*\n+", "\n", cleaned)
    # Clean up leftover comma/colon/semicolon punctuation from a removed
    # label (e.g. "Client: Deloitte, Experience: 5 years" -> after removing
    # "Client: Deloitte, " a line might start with a stray ", "). Hyphen is
    # deliberately NOT included here - stripping it would also destroy
    # genuine bullet markers ("- Item") on lines that were never touched by
    # the label removal above, wiping out the list structure.
    cleaned = re.sub(r"^[ \t,;:]+", "", cleaned, flags=re.MULTILINE)
    return cleaned.strip()


def beautify_description(text: str) -> str:
    """Format description text as clean, compact lines: one sentence or
    bullet point per line, with NO blank lines in between (per requirement:
    "neat line by line without extra spaces").

    This function only ever rearranges whitespace/line breaks around
    punctuation and bullet glyphs that are already present in the input.
    It never adds, removes, or rewrites any words - so it cannot introduce
    hallucinated content. Whatever text goes in comes back out with the same
    words, just reformatted onto separate lines.
    """
    if not text:
        return ""

    # Strip a leading "Description:"/"Job Description:"/"JD:"/"JD-" label if the
    # text itself starts with it (e.g. when an LLM echoes the field's own label
    # back as the first line of its "description" value).
    text = re.sub(
        r'^\s*(job\s*description|description|jd)\s*[:\-–—]?\s*',
        '',
        text,
        count=1,
        flags=re.IGNORECASE,
    )

    # Normalise Word/Outlook list and separator artifacts before deciding how
    # to format, so structured JDs are recognised as structured:
    #  * a horizontal rule ("________", "------", "======") is a visual
    #    separator, not content - turn it into a blank line (section break)
    #    instead of letting it get glued inline into the text;
    #  * Word's nested bullet is a bare lowercase "o" + whitespace
    #    ("o      Design ...") - treat it as an indented sub-bullet;
    #  * collapse the wide gap Word leaves after a bullet glyph ("•      Item").
    normalized_lines = []
    for _ln in text.splitlines():
        _stripped = _ln.strip()
        if re.fullmatch(r'[-=_*~#]{5,}', _stripped):
            normalized_lines.append("")
            continue
        _m = re.match(r'^\s*o\s+(\S.*)$', _ln)
        if _m:
            normalized_lines.append("    – " + _m.group(1).strip())
            continue
        _m = re.match(r'^\s*([•●▪‣∙])\s+(\S.*)$', _ln)
        if _m:
            normalized_lines.append(f"{_m.group(1)} {_m.group(2).strip()}")
            continue
        normalized_lines.append(_ln)
    text = "\n".join(normalized_lines)

    # If the description is already well-structured - bullets already sitting
    # on their own lines, including indented sub-bullets (e.g. "• Proven
    # experience...\n  – GTS Compliance: ...") - leave it alone rather than
    # flattening and re-splitting it. The flatten step below joins everything
    # onto one line first, and the re-split step only recognizes "•"/"*" as
    # bullet markers, not "-"/"–" - so an already-good nested list using "–"
    # sub-bullets would get merged back into one run-on line instead of
    # staying structured. Minimal cleanup only: trim trailing whitespace,
    # collapse multiple consecutive blank lines down to one (a single blank
    # line is kept as the section/heading separator that made the original
    # readable), and drop leading/trailing blank lines - preserving each
    # line's existing indentation/marker exactly as given.
    raw_lines = text.splitlines()
    non_empty_lines = [l for l in raw_lines if l.strip()]
    bullet_like_lines = [
        l for l in non_empty_lines
        if re.match(r'^\s*[•●▪‣◦∙\u2013\u2014\-\*]\s+\S', l)
        or re.match(r'^\s*\d+[\.\)]\s+\S', l)
    ]
    already_well_formatted = (
        len(non_empty_lines) >= 3
        and len(bullet_like_lines) / len(non_empty_lines) >= 0.5
    )
    if already_well_formatted:
        out_lines = []
        prev_blank = True  # starts True so any leading blank lines are dropped
        for raw_line in raw_lines:
            if not raw_line.strip():
                if not prev_blank:
                    out_lines.append("")
                    prev_blank = True
            else:
                out_lines.append(raw_line.rstrip())
                prev_blank = False
        while out_lines and not out_lines[-1].strip():
            out_lines.pop()
        return "\n".join(out_lines)

    # Flatten ALL existing line breaks/whitespace runs into single spaces
    # first. This is essential: plain-text emails often hard-wrap a sentence
    # across several lines (e.g. "• 2-4 years\nof professional experience...")
    # at a fixed column width. Without this step, those original wraps just
    # pass straight through untouched, since the logic below only ADDS line
    # breaks around punctuation/bullets - it doesn't remove existing ones.
    # Flattening first means the final line structure is always rebuilt
    # purely from sentence-ending punctuation and bullet markers, regardless
    # of how the source email happened to be wrapped.
    text = re.sub(r'\s+', ' ', text).strip()

    # Normalize all common bullet glyphs (•, ●, ▪, ‣, ◦, ∙, and "*" used as a
    # bullet) onto their own line with a single consistent marker.
    text = re.sub(r'\s*[•●▪‣◦∙]\s*', '\n• ', text)
    text = re.sub(r'\s*\*\s+', '\n• ', text)

    # Break onto a new line after every sentence-ending ./!/? that's followed
    # by the start of a new sentence, bullet, or numbered item. Single
    # newline only (no blank line) to keep the output compact.
    text = re.sub(r'([.!?])\s+(?=[A-Z•\-\d])', r'\1\n', text)

    # Put section headers like "Responsibilities:" or "Key Responsibilities:"
    # on their own line (as a whole phrase - don't split the modifier word
    # like "Key" or "Technical" off from the header it belongs to). Compound
    # phrases must be listed as flat alternatives (not a nested optional
    # group), otherwise the regex engine can backtrack to match starting at
    # the internal space and split e.g. "Key Responsibilities" into "Key" /
    # "Responsibilities:" on separate lines.
    text = re.sub(
        r'(?:^|\s+)(Key\s+Responsibilities|Technical\s+Skills|Key\s+Skills|Preferred\s+Qualifications|'
        r'Required\s+Skills|Roles?\s+(?:and|&)\s+Responsibilities|'
        r'Responsibilities|Requirements|Qualifications|Experience|Skills|'
        r'Duties|Required|Preferred):',
        r'\n\1:',
        text,
    )

    formatted_lines = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue  # drop blank lines entirely - "without extra spaces"

        # Drop standalone "Description"/"Job Description"/"JD" heading lines
        # entirely - the field itself IS the description, so the label adds
        # nothing and should not appear in the stored text.
        if re.match(r'^(job\s*description|description|jd)\s*[:\-–—]?\s*$', line, re.IGNORECASE):
            continue

        bullet_match = re.match(r'^[\-•\*]\s*(.+)', line)
        if bullet_match:
            formatted_lines.append(f"• {bullet_match.group(1).strip()}")
            continue

        number_match = re.match(r'^(\d+)[\.\)]\s*(.+)', line)
        if number_match:
            formatted_lines.append(f"{number_match.group(1)}. {number_match.group(2).strip()}")
            continue

        formatted_lines.append(line)

    return "\n".join(formatted_lines).strip()


def strip_email_signature(text: str) -> str:
    """Strip email signature and job portal metadata from text.
    
    This removes:
    1. Email signatures (Thanks & Regards, etc.)
    2. Naukri.com/job portal metadata headers (Role:, Industry Type:, Department:, etc.)
    
    This is used before LLM processing to prevent extracting data from signatures or metadata.
    """
    if not text:
        return ""

    # Normalize NBSP/zero-width chars first so signature/metadata detection
    # below (which relies on plain-space substring/regex matches) can't be
    # silently defeated by invisible unicode whitespace from HTML sources.
    text = normalize_unicode_whitespace(text)

    # First, remove Naukri.com and job portal metadata sections at the beginning
    # These typically include: Role:, Industry Type:, Department:, Employment Type:, Location:, etc.
    lines = text.split('\n')
    job_content_start_idx = 0
    
    # Look for where actual job content starts (after metadata)
    # Metadata lines typically match pattern: "Field Name: Value" or just "Field Name:" with URLs
    metadata_patterns = [
        r'^Role:',
        r'^Industry Type:',
        r'^Department:',
        r'^Employment Type:',
        r'^Company Name:',
        r'^Role Category:',
        r'^Education:',
        r'^Location:',  # This is the metadata location we want to ignore
    ]

    # Greeting/salutation lines at the top of the mail (Hi, Hello, Dear Team, etc.)
    # These should never be mistaken for the start of actual job content.
    greeting_pattern = re.compile(
        r'^(hi|hello|hey|dear|greetings|good\s+(morning|afternoon|evening))\b'
        r'[\s,]*[A-Za-z/.\- ]{0,40}[!,.]?\s*$',
        re.IGNORECASE,
    )

    # "Description" / "Job Description" / "JD" heading lines (with or without
    # trailing content on the same line) — these just label the block that
    # follows and shouldn't be mistaken for the start of actual job content.
    description_heading_pattern = re.compile(
        r'^(job\s*description|description|jd)\s*[:\-–—]?\s*$',
        re.IGNORECASE,
    )
    
    # Skip metadata lines at the beginning
    for i, line in enumerate(lines):
        line_stripped = line.strip()
        if not line_stripped:
            continue
        
        # Check if this is a metadata line
        is_metadata = False
        for pattern in metadata_patterns:
            if re.match(pattern, line_stripped, re.IGNORECASE):
                is_metadata = True
                break
        
        # Also skip lines that are just URLs
        if line_stripped.startswith('http://') or line_stripped.startswith('https://') or line_stripped.startswith('<http'):
            is_metadata = True

        # Also skip standalone greeting/salutation lines (e.g. "Hi Team,", "Hello,", "Dear All,")
        if not is_metadata and greeting_pattern.match(line_stripped):
            is_metadata = True

        # Also skip standalone "Description"/"Job Description"/"JD" heading lines
        if not is_metadata and description_heading_pattern.match(line_stripped):
            is_metadata = True
        
        if not is_metadata and len(line_stripped) > 10:
            # Found the start of actual job content
            job_content_start_idx = i
            break
    
    # Now remove signature from the end
    # Signature can start with various markers including company name patterns.
    # Allow optional leading punctuation (^[\*\-•\s]*) before each marker -
    # HTML->text conversion of bold-formatted signatures often leaves a stray
    # "*" directly attached to the first word (e.g. "*Best Regards,Name"),
    # which a bare "^Best Regards" anchor would never match.
    signature_start_markers = [
        r"^[\*\-•\s]*Thanks & Regards,?",
        r"^[\*\-•\s]*Thanks and Regards,?",
        r"^[\*\-•\s]*Best Regards,?",
        r"^[\*\-•\s]*Kind Regards,?",
        r"^[\*\-•\s]*Warm Regards,?",
        r"^[\*\-•\s]*Regards,?",
        r"^[\*\-•\s]*Sincerely,?",
        r"^[\*\-•\s]*Best,?",
        r"^[\*\-•\s]*Cheers,?",
        r"^\*?MLOPS Solutions",  # Company-specific signature (with optional asterisk)
        r"^\*?Locations:",  # Location in signature (with optional asterisk)
        r"^\*?Building No",  # Address in signature (with optional asterisk)
    ]
    
    signature_start_idx = None
    
    for i in range(job_content_start_idx, len(lines)):
        line_stripped = lines[i].strip()
        for marker_pattern in signature_start_markers:
            if re.match(marker_pattern, line_stripped, re.IGNORECASE):
                signature_start_idx = i
                break
        if signature_start_idx is not None:
            break
    
    # Extract only the job content (after metadata, before signature)
    if signature_start_idx is not None:
        return '\n'.join(lines[job_content_start_idx:signature_start_idx])
    else:
        return '\n'.join(lines[job_content_start_idx:])
    
    return text


def sanitize_description_from_email(text: str) -> str:
    """Build a description from raw email text by removing company/salary/budget lines and email signatures.

    Rules:
    - Drop lines that start with any of the following labels (case-insensitive):
      company name, company, client, client name, client details, salary, budget
      with optional ':'/'-' after the label.
    - Drop lines containing 'salary' or 'budget' anywhere.
    - Drop standalone greeting/salutation lines at the top of the mail (e.g. 'Hi Team,', 'Hello,', 'Dear All,').
    - Drop email signature blocks starting at common indicators like 'Best regards', 'Regards', 'Thanks', etc.
    - Drop contact-detail lines (phone numbers, email addresses, URLs) and lines starting with 📞, 📧, 🌐.
    - Preserve paragraph breaks, bullets, and numbered lists for readable formatting.
    """
    if not text:
        return ""

    # Normalize NBSP/zero-width chars first so signature/greeting/heading
    # detection below (which relies on plain-space substring/regex matches)
    # can't be silently defeated by invisible unicode whitespace from HTML
    # sources - e.g. "Best\xa0Regards" (NBSP) would otherwise NOT match the
    # "best regards" substring check, letting the entire signature block
    # (and anything after it) slip straight through undetected.
    text = normalize_unicode_whitespace(text)

    # Also strip common HTML->text conversion artifacts that don't carry any
    # job-description meaning: embedded-image alt-text placeholders (e.g.
    # "[image: Mobile phone - Free technology icons]") and stray markdown-
    # style bold asterisks left over from imperfectly-converted <b>/<strong>
    # tags (e.g. "*Required skills" instead of "Required skills").
    text = re.sub(r'\[image:[^\]]*\]', '', text, flags=re.IGNORECASE)
    text = re.sub(r'(?<!\w)\*(?=\w)|(?<=\w)\*(?!\w)', '', text)

    banned_prefixes = (
        "company name",
        "company",
        "client",
        "client name",
        "client details",
        "salary",
        "budget",
    )
    # Substring indicators used for the remaining signature markers (multi-word phrases
    # where a simple 'in' check is safe and won't false-positive on job content).
    signature_indicators = (
        "best regards",
        "kind regards",
        "thanks & regards",
        "thanks and regards",
        "thank you",
        "sincerely",
        "warm regards",
        "hr recruiter",
        "building no",
        "phone:",
        "email:",
    )
    # Line-start regex markers for shorter/ambiguous signature words (e.g. bare "Regards",
    # "Cheers", "Best") so they only match when they're the whole line/salutation,
    # not when they appear mid-sentence inside real job content.
    signature_line_start_patterns = (
        re.compile(r"^regards\.?,?\s*$", re.IGNORECASE),
        re.compile(r"^cheers[!.,]?\s*$", re.IGNORECASE),
        re.compile(r"^best[!.,]?\s*$", re.IGNORECASE),
    )
    # Standalone greeting/salutation lines (e.g. "Hi Team,", "Hello,", "Dear Sir/Madam,")
    greeting_pattern = re.compile(
        r'^(hi|hello|hey|dear|greetings|good\s+(morning|afternoon|evening))\b'
        r'[\s,]*[A-Za-z/.\- ]{0,40}[!,.]?\s*$',
        re.IGNORECASE,
    )
    # "Description" / "Job Description" / "JD" heading lines. These just label
    # the block that follows and add no information to a field that IS already
    # the description, so drop the label. If actual content follows the label
    # on the same line (e.g. "Description: We need a..."), keep that content
    # and only strip the label part.
    description_heading_pattern = re.compile(
        r'^(job\s*description|description|jd)\s*[:\-–—]+\s*(.*)$',
        re.IGNORECASE,
    )
    # A bare heading with no punctuation at all (e.g. just "JD" or "Description"
    # on its own line).
    description_heading_bare_pattern = re.compile(
        r'^(job\s*description|description|jd)\s*$',
        re.IGNORECASE,
    )
    # Standalone structured metadata lines (e.g. "Exp – 3-8 Yrs", "Primary
    # Skill Required for the Role – Qlik Sense", "Positions – 2") that
    # duplicate fields already extracted separately (experience, key_skills,
    # etc.) and don't belong in the free-text description. A real separator
    # is required (not optional) so this can't false-positive on genuine
    # prose lines like "Experience in leading distributed teams...".
    structured_metadata_pattern = re.compile(
        r'^(exp|experience level|primary\s+skill(?:s)?(?:\s+required(?:\s+for\s+the\s+role)?)?|'
        r'positions?|no\.?\s*of\s*positions?|openings?)\s*[:\-–—]\s*\S',
        re.IGNORECASE,
    )
    cleaned_lines = []
    in_signature = False

    email_re = re.compile(r"[\w\.-]+@[\w\.-]+\.[a-zA-Z]{2,}")
    phone_re = re.compile(r"\+?\d[\d \-()]{6,}")
    url_re = re.compile(r"(https?://\S+|www\.\S+)", re.IGNORECASE)

    for raw_line in text.splitlines():
        line = raw_line.strip()

        # Normalize for checks
        l = line.lower()

        # Start of signature? If yes, ignore the remainder.
        # 1) Multi-word phrases (safe substring match).
        # 2) Bare short words like "Regards" / "Best" / "Cheers" - only when they're
        #    the whole line, so we don't accidentally trigger on job content.
        if any(ind in l for ind in signature_indicators) or any(
            p.match(line) for p in signature_line_start_patterns
        ):
            in_signature = True
        if in_signature:
            continue

        # Skip empty lines but preserve paragraph separation (we'll coalesce later)
        if not line:
            cleaned_lines.append("")
            continue

        # Skip header-like banned labels
        if re.match(rf"^({'|'.join([re.escape(p) for p in banned_prefixes])})\s*[:\-–—]?\s*", l):
            continue

        # Skip standalone greeting/salutation lines (e.g. "Hi Team,", "Hello,", "Dear All,")
        if greeting_pattern.match(line):
            continue

        # Drop "Description"/"Job Description"/"JD" heading lines. If content
        # follows the label on the same line, keep just that content instead
        # of dropping the whole line.
        if description_heading_bare_pattern.match(line):
            continue
        heading_match = description_heading_pattern.match(line)
        if heading_match:
            remainder = heading_match.group(2).strip()
            if remainder:
                line = remainder
                l = line.lower()
            else:
                continue

        # Drop standalone structured metadata lines (Exp/Primary Skill/Positions)
        if structured_metadata_pattern.match(line):
            continue

        # Skip free-form salary/budget mentions
        if ("salary" in l) or ("budget" in l):
            continue

        # Skip explicit contact-detail lines
        if line.startswith("📞") or line.startswith("📧") or line.startswith("🌐"):
            continue
        if email_re.search(line) or phone_re.search(line) or url_re.search(line):
            continue

        cleaned_lines.append(line)

    # Build output with proper paragraph breaks
    result_lines = []
    prev_was_blank = False
    
    for line in cleaned_lines:
        if not line:
            if not prev_was_blank:  # Only add one blank line between paragraphs
                result_lines.append("")
                prev_was_blank = True
        else:
            result_lines.append(line)
            prev_was_blank = False
    
    result = "\n".join(result_lines).strip()

    # Detect and cut off duplicate content. Some emails (e.g. reply threads
    # that restate or quote the original JD again further down, sometimes
    # after a signature block) end up with the same description text
    # appearing twice - often with slightly different formatting between
    # the two copies (different bullet markers, capitalization, or spacing,
    # e.g. one copy run-on/merged from messy HTML and the other cleanly
    # line-broken). A plain exact-substring check would miss that, so
    # compare a normalized (lowercased, punctuation/whitespace-stripped)
    # version of each line instead, then truncate at the actual line
    # boundary once a long enough repeated run is found.
    def _normalize_for_dup_compare(s):
        return re.sub(r'[^a-z0-9]+', ' ', s.lower()).strip()

    non_blank_indices = [i for i, l in enumerate(result_lines) if l.strip()]
    if len(non_blank_indices) >= 4:
        combined = ""
        offsets = []  # (char offset into `combined`, index into result_lines)
        for idx in non_blank_indices:
            offsets.append((len(combined), idx))
            combined += _normalize_for_dup_compare(result_lines[idx]) + " "

        if len(combined) > 200:
            anchor_len = 80
            anchor = combined[:anchor_len]
            if anchor.strip():
                second_pos = combined.find(anchor, anchor_len)
                if second_pos != -1:
                    cut_idx = next(
                        (idx for offset, idx in offsets if offset >= second_pos),
                        None,
                    )
                    if cut_idx is not None and cut_idx > 0:
                        result_lines = result_lines[:cut_idx]
                        result = "\n".join(result_lines).strip()

    # Apply beautification to format the cleaned text
    return beautify_description(result)


def _content_shingles(text, n=3):
    """Set of word n-grams for `text`, ignoring case, punctuation, markdown
    bold asterisks, bullets, link syntax and "[image: ...]" placeholders, so
    two renderings of the same content (plain-text vs HTML-converted) compare
    as (nearly) identical while genuinely different jobs do not."""
    s = normalize_unicode_whitespace(text or "")
    s = re.sub(r'\[image:[^\]]*\]', ' ', s, flags=re.IGNORECASE)
    s = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', s)
    words = re.sub(r'[^a-z0-9]+', ' ', s.lower()).split()
    if not words:
        return set()
    if len(words) < n:
        return {" ".join(words)}
    return {" ".join(words[i:i + n]) for i in range(len(words) - n + 1)}


def _shingle_overlap(a, b):
    """Return (jaccard, containment) for two shingle sets. Containment is
    |a&b| / min(|a|,|b|), so a copy that is a subset of the other still scores 1."""
    if not a or not b:
        return 0.0, 0.0
    inter = len(a & b)
    return inter / len(a | b), inter / min(len(a), len(b))


def merge_alternative_body_parts(plain_text, html_text):
    """Combine the text/plain and text/html renderings of an email body.

    If both carry essentially the same content (the normal multipart/alternative
    case) only ONE copy is returned - the HTML-derived one when it is complete,
    since it keeps bullets and has no "*bold*" / "[image: ...]" artifacts.
    If the two parts are genuinely different, they are concatenated exactly as
    before so no content is lost.
    """
    plain_text = plain_text or ""
    html_text = html_text or ""
    if not plain_text.strip():
        return html_text
    if not html_text.strip():
        return plain_text

    plain_sh = _content_shingles(plain_text)
    html_sh = _content_shingles(html_text)
    _, containment = _shingle_overlap(plain_sh, html_sh)
    if containment >= 0.8:
        use_html = len(html_sh) >= 0.8 * len(plain_sh)
        print(
            "[DEBUG] Email has text/plain and text/html parts with the same content "
            f"(overlap={containment:.2f}); using the {'HTML' if use_html else 'plain-text'} "
            "copy only."
        )
        return html_text if use_html else plain_text
    return plain_text + html_text


def dedupe_near_duplicate_sections(sections, threshold=0.85):
    """Drop job sections that are near-identical copies of an earlier section
    (e.g. the same JD present twice). Uses word-3-gram Jaccard similarity, so
    two different jobs that merely share boilerplate are NOT merged."""
    kept = []
    kept_shingles = []
    for sec in sections:
        sh = _content_shingles(sec)
        is_dup = False
        for ksh in kept_shingles:
            jaccard, _ = _shingle_overlap(sh, ksh)
            if jaccard >= threshold:
                is_dup = True
                break
        if is_dup:
            first_line = sec.strip().splitlines()[0][:60] if sec.strip() else ""
            print(f"[DEBUG] Dropping near-duplicate job section starting with '{first_line}...'")
            continue
        kept.append(sec)
        kept_shingles.append(sh)
    return kept


# First line of a chunk that is just ANOTHER SECTION OF THE SAME JD (e.g.
# "Required Qualifications and Experience", "Preferred Skills", "Key
# Responsibilities"), as opposed to the start of a new job order.
_JD_CONTINUATION_HEADING_RE = re.compile(
    r"^\W*(?:(?:required|preferred|key|minimum|desired|mandatory|additional|technical|core|"
    r"essential|good\s+to\s+have|nice\s+to\s+have)\s+)?"
    r"(?:qualifications?|skills?|requirements?|responsibilit(?:y|ies)|experience|education|"
    r"certifications?|competenc(?:y|ies)|duties|benefits|perks|compensation|"
    r"about\s+(?:us|the\s+(?:role|company|team|client))|what\s+we\s+offer|why\s+join(?:\s+us)?|"
    r"job\s+description|description|(?:role|job)\s+(?:overview|summary)|overview|summary|"
    r"nice\s+to\s+have|good\s+to\s+have|selection\s+process|interview\s+process|"
    r"notice\s+period|how\s+to\s+apply)\b",
    re.IGNORECASE,
)


def split_multiple_job_orders(text):
    """Split text into job order sections, then drop any section that is just a
    near-duplicate copy of another (same JD repeated), so one job order never
    becomes two."""
    sections = _split_multiple_job_orders_impl(text)
    if len(sections) > 1:
        deduped = dedupe_near_duplicate_sections(sections)
        if len(deduped) != len(sections):
            print(
                f"[DEBUG] split_multiple_job_orders: {len(sections)} sections reduced to "
                f"{len(deduped)} after removing duplicates."
            )
        return deduped
    return sections


def _split_multiple_job_orders_impl(text):
    """
    Split attachment or email body text into multiple job order sections using job title-like headers.
    Returns a list of job order text blocks.
    """
    import re

    text = preprocess_job_text(text)

    # 0a. Detect "Designation:-" style headers first (common in Indian IT job postings)
    # This should take precedence over experience-based splitting to preserve per-role boundaries.
    designation_split_pattern = r"(?im)^\s*designation\s*[:\-\u2013\u2014]"
    designation_matches = list(re.finditer(designation_split_pattern, text))
    if len(designation_matches) > 1:
        job_sections = []
        for i, match in enumerate(designation_matches):
            start = match.start()
            end = designation_matches[i + 1].start() if i + 1 < len(designation_matches) else len(text)
            section = text[start:end].strip()
            if len(section) > 100:
                job_sections.append(section)
        if len(job_sections) > 1:
            print(f"[DEBUG] split_multiple_job_orders: Found {len(job_sections)} job sections (Designation pattern).")
            return job_sections
    
    # 0. Detect tabular format with "Budget : X Lpa" or "CTC : X LPA" pattern
    # This pattern marks the END of each job section in tabular emails
    budget_pattern = r"(?:Budget|CTC|Salary)\s*:\s*\d+\.?\d*\s*(?:Lpa|LPA|Lakhs?)"
    budget_matches = list(re.finditer(budget_pattern, text, re.IGNORECASE))
    if len(budget_matches) > 1:
        print(f"[DEBUG] Found {len(budget_matches)} Budget patterns in text")
        job_sections = []
        
        for i, match in enumerate(budget_matches):
            # Each section runs from after the previous budget to this budget
            if i == 0:
                # First section starts from the beginning of the text
                start = 0
            else:
                # Start after the previous budget match
                prev_end = budget_matches[i-1].end()
                # Skip past any trailing numbers (position counts) and empty lines
                remaining = text[prev_end:match.start()]
                # Find where actual content starts (skip number-only lines, empty lines)
                content_start = 0
                for line in remaining.split('\n'):
                    line_stripped = line.strip()
                    # Skip empty lines and standalone numbers (position count like "4" or "5")
                    if not line_stripped or (line_stripped.isdigit() and len(line_stripped) <= 2):
                        content_start += len(line) + 1
                    else:
                        break
                start = prev_end + content_start
            
            # End at the end of this budget line
            end = match.end()
            
            # Also include position count line after budget if present
            remaining_after = text[end:]
            pos_match = re.match(r'\s*(\d{1,2})\s*(?:\n|$)', remaining_after)
            if pos_match:
                end += pos_match.end()
            
            section = text[start:end].strip()
            
            # Validate section has substantial content
            if len(section) > 50:
                # Debug: show first line of section
                first_line = section.split('\n')[0][:60] if section else ""
                print(f"[DEBUG] Job section {i+1}: starts with '{first_line}...'")
                job_sections.append(section)
        
        # Capture any trailing content after the last budget match as an extra section
        last_end = budget_matches[-1].end()
        trailing = text[last_end:].strip()
        if trailing and len(trailing) > 50:
            print(f"[DEBUG] Adding trailing job section after last budget: '{trailing.splitlines()[0][:60]}...'")
            job_sections.append(trailing)

        if len(job_sections) > 1:
            print(f"[DEBUG] split_multiple_job_orders: Found {len(job_sections)} job sections (Budget/CTC pattern).")
            return job_sections
    
    # 0b. Detect "Experience X to Y years" or "Xyears to Y years" pattern at end of each job
    exp_pattern = r"Experience\s*:?\s*\d+\s*(?:years?)?\s*(?:to|-)\s*\d+\s*years?"
    exp_matches = list(re.finditer(exp_pattern, text, re.IGNORECASE))
    if len(exp_matches) > 1:
        job_sections = []
        for i, match in enumerate(exp_matches):
            if i == 0:
                start = 0
            else:
                start = exp_matches[i-1].end()
                # Skip whitespace/newlines
                while start < match.start() and text[start] in ' \n\r\t':
                    start += 1
            end = match.end()
            section = text[start:end].strip()
            if len(section) > 100:
                job_sections.append(section)
        if len(job_sections) > 1:
            print(f"[DEBUG] split_multiple_job_orders: Found {len(job_sections)} job sections (Experience pattern).")
            return job_sections
    
    # 0c. Detect numbered job headers like "Job 1:", "Position 1:", "Req ID: 123"
    numbered_job_pattern = r"(?:Job|Position|Requirement|Req|Opening)\s*(?:#|ID|No\.?)?\s*:?\s*\d+"
    numbered_matches = list(re.finditer(numbered_job_pattern, text, re.IGNORECASE))
    if len(numbered_matches) > 1:
        job_sections = []
        for i, match in enumerate(numbered_matches):
            start = match.start()
            end = numbered_matches[i + 1].start() if i + 1 < len(numbered_matches) else len(text)
            section = text[start:end].strip()
            if len(section) > 100:
                job_sections.append(section)
        if len(job_sections) > 1:
            print(f"[DEBUG] split_multiple_job_orders: Found {len(job_sections)} job sections (numbered job pattern).")
            return job_sections
    
    # 1. Split on role keyword headers (Engineer, Developer, etc.) - relaxed to not require tech keyword
    lines = text.splitlines()
    split_indices = []
    role_keywords = ["Engineer", "Developer", "Specialist", "Lead", "Manager", "Architect", "Analyst", "Consultant", "Designer", "Administrator"]
    for i in range(len(lines)):
        line = lines[i].strip()
        prev_line_blank = (i == 0) or (lines[i-1].strip() == "")
        # Skip lines that start with dash, bullet, or are too short/long
        if not prev_line_blank or line.startswith("-") or line.startswith("•") or line[:2].isdigit() or len(line) < 8 or len(line) > 80:
            continue
        # Skip lines that are clearly context/descriptions about teams (e.g., "The Internal Client Services team")
        if line.lower().startswith(("the ", "this ", "our ")) and "team" in line.lower():
            continue
        # Check if line looks like a job title (contains role keyword, no common description words)
        has_role = any(rk.lower() in line.lower() for rk in role_keywords)
        is_description = any(x in line.lower() for x in ["responsibilities", "requirements", "skills", "qualifications", "experience required", "job description", "must have", "good to have", "team at", "supports the"])
        if has_role and not is_description:
            split_indices.append(i)
    
    if split_indices and split_indices[0] != 0:
        split_indices = [0] + split_indices
    if len(split_indices) > 1:
        job_sections = []
        for idx, start in enumerate(split_indices):
            end = split_indices[idx+1] if idx+1 < len(split_indices) else len(lines)
            section = '\n'.join(lines[start:end]).strip()
            if len(section) > 100:
                job_sections.append(section)
        if len(job_sections) > 1:
            print(f"[DEBUG] split_multiple_job_orders: Found {len(job_sections)} job sections (role keyword pattern).")
            return job_sections
    
    # 2. Fallback: split on strong title-case lines
    # Guardrail: only allow this if we have at least 2 explicit job-header markers.
    # This prevents a single long JD (with section headings like "Responsibilities")
    # from being split into fake multiple jobs.
    explicit_header_pattern = (
        r"(?im)^\s*(?:job\s*title|title|position|role|opening|requirement)\s*[:\-–—]"
    )
    explicit_header_count = len(re.findall(explicit_header_pattern, text))

    if explicit_header_count < 2:
        print(
            "[DEBUG] split_multiple_job_orders: Skipping title-pattern split "
            f"(explicit job headers found={explicit_header_count})."
        )
    
    job_title_pattern = r"(?m)^(?:\*|\s*\*|\s*\*\s*)?([A-Z][A-Za-z0-9/&()\-]+(?: [A-Z][A-Za-z0-9/&()\-]+){0,7})(?:\s*\*|\s*\*\s*)?$"
    matches = list(re.finditer(job_title_pattern, text))
    job_sections = []
    if explicit_header_count >= 2 and matches and len(matches) > 1:
        for i, match in enumerate(matches):
            start = match.start()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            section = text[start:end].strip()
            if len(section) > 100:
                job_sections.append(section)
        if len(job_sections) > 1:
            print(f"[DEBUG] split_multiple_job_orders: Found {len(job_sections)} job sections (title pattern).")
            return job_sections
    
    # 3. Fallback: split on page breaks or strong separators
    page_break_pattern = r"(?:\n\s*[-=_]{5,}\s*\n)"
    sections = re.split(page_break_pattern, text)
    if len(sections) > 1:
        # Guardrail: a horizontal rule (Outlook/Word put "________" lines between
        # the sections of ONE job description) is NOT proof of a new job order.
        # A chunk after a rule is only a new job if it has its own job header
        # (Title:/Position:/...) or does not read like another section of the
        # previous JD. Chunks that start with a JD section heading ("Required
        # Qualifications", "Preferred Skills", "Key Responsibilities", ...) and
        # have no job header of their own are merged back into the previous
        # chunk instead of being inserted as separate job orders.
        merged = []
        leading = []  # header-less chunks seen before the first real job chunk
        for chunk in sections:
            chunk = chunk.strip()
            if not chunk:
                continue
            has_header = bool(re.search(explicit_header_pattern, chunk))
            first_line = chunk.splitlines()[0].strip()
            is_continuation = (not has_header) and bool(
                _JD_CONTINUATION_HEADING_RE.match(first_line)
            )
            if is_continuation and merged:
                merged[-1] = merged[-1] + "\n\n" + chunk
            elif is_continuation:
                leading.append(chunk)
            else:
                if leading and not merged:
                    chunk = "\n\n".join(leading + [chunk])
                    leading = []
                merged.append(chunk)
        if not merged and leading:
            merged = ["\n\n".join(leading)]
        job_sections = [s for s in merged if len(s) > 100]
        if len(job_sections) > 1:
            print(f"[DEBUG] split_multiple_job_orders: Found {len(job_sections)} job sections (page break pattern).")
            return job_sections
        if len(sections) > len(job_sections):
            print(
                "[DEBUG] split_multiple_job_orders: horizontal rules found but the chunks are "
                "sections of a single JD - not splitting."
            )
    
    # 4. Fallback: split on known job field headers
    job_separators = [
        r"\n\s*Title\s*[:\-]",
        r"\n\s*Job Title\s*[:\-]",
        r"\n\s*Position\s*[:\-]",
        r"\n\s*Opening\s*[:\-]",
        r"\n\s*Role\s*[:\-]",
    ]
    separator_pattern = "|".join(job_separators)
    # Guardrail: a single "Job Title:" header is NOT evidence of multiple jobs.
    # re.split() on one match returns [preamble, rest]; if the preamble is >100
    # chars (intro text, client header, a duplicated copy, ...) that used to be
    # kept as a bogus extra "job". Require at least two headers to split.
    separator_count = len(re.findall(separator_pattern, text, flags=re.IGNORECASE))
    if separator_count >= 2:
        sections = re.split(separator_pattern, text, flags=re.IGNORECASE)
        job_sections = [s.strip() for s in sections if len(s.strip()) > 100]
        if len(job_sections) > 1:
            print(f"[DEBUG] split_multiple_job_orders: Found {len(job_sections)} job sections (header pattern).")
            return job_sections
    
    # No multiple jobs detected, return single section
    print(f"[DEBUG] split_multiple_job_orders: Found 1 job section (no split pattern matched).")
    return [text] if len(text.strip()) > 100 else []



def detect_multiple_job_indicators(text):
    """Detect if text contains indicators of multiple job orders."""
    indicators = {"multiple_jobs": False, "job_count": 0, "indicators_found": []}

    # Count job-related keywords that might indicate multiple jobs
    job_keywords = [
        "job #",
        "position #",
        "opening #",
        "role #",
        "job id:",
        "position id:",
        "opening id:",
        "role id:",
        "job code:",
        "position code:",
        "opening code:",
        "role code:",
        "job number:",
        "position number:",
        "opening number:",
        "role number:",
        "job posting #",
        "position posting #",
        "opening posting #",
        "role posting #",
        "job specification:",
        "position specification:",
        "role specification:",
        "job profile:",
        "position profile:",
        "role profile:",
    ]

    text_lower = text.lower()
    for keyword in job_keywords:
        count = text_lower.count(keyword)
        if count > 0:
            indicators["indicators_found"].append(f"{keyword}: {count}")
            indicators["job_count"] += count

    # Check for numbered patterns
    numbered_patterns = [
        r"job\s+\d+",
        r"position\s+\d+",
        r"opening\s+\d+",
        r"role\s+\d+",
        r"job\s+#\d+",
        r"position\s+#\d+",
        r"opening\s+#\d+",
        r"role\s+#\d+",
    ]

    for pattern in numbered_patterns:
        matches = re.findall(pattern, text_lower)
        if len(matches) > 1:
            indicators["indicators_found"].append(
                f"Numbered pattern '{pattern}': {len(matches)} matches"
            )
            indicators["job_count"] += len(matches)

    # Check for page breaks or document separators
    page_patterns = [
        r"page\s+\d+",
        r"page\s+\d+\s+of\s+\d+",
        r"\={3,}",
        r"\-{3,}",
        r"\#{3,}",
        r"\_{3,}",
    ]

    for pattern in page_patterns:
        matches = re.findall(pattern, text_lower)
        if len(matches) > 1:
            indicators["indicators_found"].append(
                f"Separator pattern '{pattern}': {len(matches)} matches"
            )
            indicators["job_count"] += len(matches)

    # Determine if multiple jobs are likely
    if indicators["job_count"] > 1:
        indicators["multiple_jobs"] = True

    return indicators


def process_job_emails(db_config, organization):
    """Fetch and process unread job emails."""

    # Main connection for read-only operations like fetching owner_id.
    main_conn = connect_db(db_config)
    if not main_conn:
        print("Fatal: Could not establish a main database connection. Aborting.")
        return

    try:
        emails = fetch_unseen_emails(get_config(organization))
        if not emails:
            print("No new unread emails to process.")
            return

        print(f"Found {len(emails)} unread emails. Processing...")

        for email_data in emails:
            msg = email_data["message"]
            email_uid = email_data["uid"]
            sender = msg.get("from", "Unknown Sender")

            try:
                owner_id = fetch_owner_id(sender, main_conn)
                if not owner_id:
                    print(
                        f"Warning: Could not determine owner for {sender}. Skipping email UID {email_uid}."
                    )
                    mark_email_as_read(email_uid, get_config(organization))
                    continue

                # Pass the db_config for the new waterfall logic.
                process_email(msg, owner_id, db_config)

                mark_email_as_read(email_uid, get_config(organization))
                print(
                    f"Successfully processed and marked email UID {email_uid} as read."
                )

            except Exception as e:
                print(
                    f"!!! Fatal Error processing email from {sender} (UID: {email_uid}) !!!"
                )
                print(f"Error type: {type(e).__name__}: {e}")
                import traceback

                traceback.print_exc()
                mark_email_as_unread(email_uid, get_config(organization))
                print(
                    f"Marked email UID {email_uid} as unread due to processing failure."
                )

    finally:
        if main_conn and main_conn.is_connected():
            main_conn.close()
            print("Main database connection closed.")


def extract_section_full(text, header, section_headers):
    """Extract a full section from text starting with a given header.
    
    Args:
        text: The text to search in
        header: The section header to find (e.g., "Job Description")
        section_headers: List of all section headers to stop at
    
    Returns:
        The extracted section text, or None if not found
    """
    if not text:
        return None
    m = re.search(rf"{header}\s*[:\-\n]+([\s\S]+)", text, re.IGNORECASE)
    if not m:
        return None
    after = m.group(1)
    lines = after.splitlines()
    desc_lines = []
    for line in lines:
        lstr = line.strip().lower()
        # Stop only when we clearly hit the next section header, not on blank lines
        if any(re.match(rf"^({h})\s*[:\-]?\s*$", lstr) for h in section_headers):
            break
        desc_lines.append(line)
    # Preserve paragraph breaks
    return "\n".join(desc_lines).strip()


def process_email(msg, owner_id, db_config):
    body_text = ""  # Always initialize at the very top to avoid UnboundLocalError
    # Extract a possible job title from the body for use in job order extraction
    def extract_title_from_body(text):
        # Try to find a line like 'Title – ...' or 'Title: ...' or 'Position: ...'
        import re
        patterns = [
            r"^Title\s*[–\-:]\s*(.+)$",
            r"^Position\s*[–\-:]\s*(.+)$",
            r"^Role\s*[–\-:]\s*(.+)$",
        ]
        for line in text.splitlines():
            for pat in patterns:
                m = re.match(pat, line.strip(), re.IGNORECASE)
                if m:
                    return m.group(1).strip()
        return None

    def extract_title_from_section(section_text):
        """Extract per-section title from explicit markers (prefer Designation for split jobs)."""
        if not section_text:
            return None
        patterns = [
            r"^Designation\s*[:\-\u2013\u2014]+\s*(.+)$",
            r"^Job\s*Title\s*[:\-\u2013\u2014]+\s*(.+)$",
            r"^Title\s*[:\-\u2013\u2014]+\s*(.+)$",
            r"^Position\s*[:\-\u2013\u2014]+\s*(.+)$",
            r"^Role\s*[:\-\u2013\u2014]+\s*(.+)$",
        ]
        for line in section_text.splitlines():
            line_s = line.strip()
            for pat in patterns:
                m = re.match(pat, line_s, re.IGNORECASE)
                if m:
                    t = re.sub(r"\s+", " ", m.group(1)).strip()
                    t = re.sub(r"^[\-–—•\s]+", "", t).strip()
                    return t if t else None
        return None

    """
    Process a single email. Each valid job found will be inserted in its own transaction.
    """
    subject = msg.get("subject", "No Subject")
    print(f"\nProcessing email - Subject: {subject}")

    attachments_processed = False
    temp_dir = "attachments"
    os.makedirs(temp_dir, exist_ok=True)

    inserted_jobs = set()  # Track unique jobs by (title, company, location)

    # Diagnostic: show exactly which MIME parts this email is made of. A mail
    # client only DISPLAYS one rendering of the body, so a body that is stored
    # twice (text/plain + text/html) or a JD that is also attached as a file is
    # invisible when you open the email - but obvious in this line.
    try:
        mime_summary = []
        for _p in msg.walk():
            if _p.get_content_maintype() == "multipart":
                continue
            _size = len(_p.get_payload(decode=True) or b"")
            _is_att = "attachment" in str(_p.get("Content-Disposition"))
            mime_summary.append(
                f"{_p.get_content_type()}"
                f"{' [attachment: ' + str(_p.get_filename()) + ']' if _is_att else ''}"
                f" ~{_size} bytes"
            )
        print(f"[DEBUG] MIME parts: {mime_summary}")
    except Exception as _mime_err:
        print(f"[DEBUG] Could not summarize MIME parts: {_mime_err}")

    # Get body text first, as it might be needed for company name detection
    if msg.is_multipart():
        # A multipart/alternative email (Gmail, Outlook, etc.) carries the SAME
        # body twice: a text/plain rendering and a text/html rendering. Appending
        # both made every JD appear twice in body_text, which the splitters then
        # treated as two separate job orders. Collect the renderings separately
        # and merge them so identical content is only used once.
        plain_parts = []
        html_parts = []
        for part in msg.walk():
            content_type = part.get_content_type()
            disposition = str(part.get("Content-Disposition"))
            if (
                "attachment" not in disposition
                and part.get_content_maintype() != "multipart"
            ):
                if content_type == "text/plain":
                    try:
                        plain_parts.append(
                            part.get_payload(decode=True).decode("utf-8", "ignore")
                        )
                    except Exception:
                        pass
                elif content_type == "text/html":
                    try:
                        html_content = part.get_payload(decode=True).decode(
                            "utf-8", "ignore"
                        )
                        html_parts.append(clean_html_content(html_content))
                    except Exception:
                        pass
        body_text = merge_alternative_body_parts(
            "".join(plain_parts), "".join(html_parts)
        )
    else:
        try:
            body_text = msg.get_payload(decode=True).decode("utf-8", "ignore")
        except:
            pass

    print(f"[DEBUG] body_text length after assembling parts: {len(body_text)} chars")
    body_title = extract_title_from_body(body_text)

    # --- Determine company name ONCE for the whole email ---
    # Try to get company from attachments first, then body, then subject
    attachment_text_for_company = None
    if msg.is_multipart():
        for part in msg.walk():
            if (
                part.get_content_maintype() == "multipart"
                or part.get("Content-Disposition") is None
            ):
                continue
            filename = part.get_filename()
            if not filename:
                continue
            filepath = os.path.join(temp_dir, filename)
            try:
                with open(filepath, "wb") as f:
                    f.write(part.get_payload(decode=True))
                text = extract_text_from_attachment(filepath)
                if text and text.strip():
                    attachment_text_for_company = text
                    break  # Use the first non-empty attachment text for company
            finally:
                pass

    # First, try to extract company from explicit "Company Name" field in Naukri.com metadata or "Client" field
    # We search in the ORIGINAL body_text (before stripping) to find these fields
    # Common patterns: "Company Name: ...", "Company: ...", "Client: ...", "Client Name: ..."
    import re
    company_name = None
    
    # Try to find company from metadata fields (Company Name, Client, etc.)
    # These patterns should match Naukri.com format
    company_field_patterns = [
        r"^Company Name\s*[:\-\u2013\u2014]\s*([^\n]+)",  # Company Name: / - / – / —
        r"^Company\s*[:\-\u2013\u2014]\s*([^\n]+)",       # Company: / - / – / —
        r"^Client\s*[:\-\u2013\u2014]\s*([^\n]+)",        # Client: / - / – / —
        r"^Client Name\s*[:\-\u2013\u2014]\s*([^\n]+)",   # Client Name: / - / – / —
    ]
    
    for pattern in company_field_patterns:
        company_field_match = re.search(pattern, body_text, re.IGNORECASE | re.MULTILINE)
        if company_field_match:
            company_from_field = company_field_match.group(1).strip()
            # Remove URL if present (e.g., "Marlabs www.marlabs.com" -> "Marlabs")
            company_from_field = re.sub(r"\s*(?:www\.|http)[^\s]*", "", company_from_field).strip()
            if company_from_field and company_from_field.lower() not in ["not specified", "n/a", "", "role"]:
                company_name = clean_company_name(company_from_field)
                print(f"[INFO] Extracted company from metadata field: '{company_name}'")
                break
    
    # If no company from metadata, use heuristic find_company_name on original body
    # This will search for known companies in DB, etc.
    if not company_name:
        company_name = find_company_name(
            None,
            attachment_text_for_company,
            subject,
            db_config,
            body_text=body_text,  # Pass original body for DB search
        )
        company_name = clean_company_name(company_name)
    # Special handling: If company name starts with "mlops", fetch "Internal Postings" from database
    if company_name and company_name.lower().startswith("mlops"):
        print(f"[INFO] Company name starts with 'mlops': '{company_name}', fetching 'Internal Postings' from database")
        try:
            temp_conn = connect_db(db_config)
            if temp_conn:
                cursor = temp_conn.cursor(dictionary=True)
                cursor.execute("SELECT name FROM company WHERE name = %s", ("Internal Postings",))
                internal_posting_result = cursor.fetchone()
                cursor.close()
                temp_conn.close()
                
                if internal_posting_result:
                    company_name = internal_posting_result["name"]
                    print(f"[INFO] Using 'Internal Postings' company from database")
                else:
                    print(f"[WARN] 'Internal Postings' not found in database, keeping original company name: '{company_name}'")
        except Exception as e:
            print(f"[ERROR] Failed to fetch 'Internal Postings' from database: {e}")
    
    print(f"[INFO] Using company name for all job orders in this email: '{company_name}'")
    
    # Extract common location from email header (look for "Location:" or "Location   " field)
    # Strip signature from body_text first to avoid extracting location from signature
    common_location = None
    body_text_no_sig = sanitize_description_from_email(body_text)  # Remove signatures
    # Stop the location capture at the next known field label OR a real newline,
    # whichever comes first. Without this, emails that pack multiple fields onto
    # one physical line (no newline between "Location:" and "Job Type:", etc.)
    # cause the regex to swallow the rest of the email into the location.
    _next_field_labels = (
        r"Job Type|Job Overview|Key Responsibilities|Roles?\s*(?:and|&)\s*Responsibilities|"
        r"Responsibilities|Requirements|Qualifications|Skills|Key Skills|Technical Skills|"
        r"Experience|CTC|Salary|Budget|Notice Period|Interview Process|Duration|"
        r"Job Description|Description|About (?:the|us)|Company|Client"
    )
    location_match = re.search(
        rf"Location\s*[:\-\t]\s*(.+?)(?=\n|(?:{_next_field_labels})\s*[:\-]|$)",
        body_text_no_sig,
        re.IGNORECASE,
    )
    if not location_match:
        location_match = re.search(r"^Location\s{2,}([^\n]+)", body_text_no_sig, re.IGNORECASE | re.MULTILINE)
    if location_match:
        loc_raw = location_match.group(1).strip()
        # Clean up pipe-separated formats like "Hyderabad | US" -> "Hyderabad"
        if "|" in loc_raw:
            common_location = loc_raw.split("|")[0].strip()
        # Extract just the city (before any parenthetical notes)
        elif "(" in loc_raw:
            common_location = loc_raw.split("(")[0].strip()
        else:
            common_location = loc_raw.split(",")[0].strip() if "," in loc_raw else loc_raw
        # Handle formats like "- Hyderabad" or "• Hyderabad"
        common_location = re.sub(r"^[\-–—•\s]+", "", common_location or "").strip()
        # Safety net: even with the bounded regex above, never trust an
        # implausibly long "location" - a real location is a short place name.
        if common_location and len(common_location) > 100:
            print(f"[WARN] Extracted common_location looks too long ({len(common_location)} chars), discarding: '{common_location[:100]}...'")
            common_location = None
        else:
            print(f"[INFO] Using common location for all job orders: '{common_location}'")
            print(f"[DEBUG] Location extracted from body (signature removed): raw='{loc_raw}' -> cleaned='{common_location}'")
    
    all_job_orders = []
    # --- Process email body for job orders ---
    if body_text.strip():
        print("\nChecking email body for job orders...")
        print(f"[DEBUG] Email body preview: {body_text[:500]}...")
        import re
        # Try to detect a company hint line like 'Beyondsoft: FTE' without overwriting the global company_name
        company_line = None
        local_company_override = None
        lines = body_text.splitlines()
        # Only inspect top-of-email lines for ad-hoc company markers like "Beyondsoft: FTE".
        # This avoids picking random job-description lines such as "computing: ...".
        for line in lines[:20]:
            line_stripped = line.strip()
            if re.match(r"^[A-Za-z0-9][A-Za-z0-9 &\-]{1,40}:\s*", line_stripped):
                company_line = line_stripped
                break
        if company_line:
            prefix, _, suffix = company_line.partition(":")
            prefix = prefix.strip()
            suffix = suffix.strip().lower()
            banned_headers = {
                "job description", "description", "location", "title", "skill", "skills",
                "experience", "qualification", "qualifications", "requirements", "responsibilities",
                "role", "position", "opening", "client", "company", "company name",
                "duties", "benefits", "work", "salary", "about"
            }
            # Additional banned phrases (commonly found in job descriptions)
            banned_phrases = [
                "responsibilities will include", "responsibilities include",
                "duties will include", "duties include", "qualifications include",
                "your responsibilities", "key responsibilities", "main responsibilities"
            ]
            employment_tokens = {
                "fte", "contract", "full-time", "full time", "part-time", "part time",
                "permanent", "c2h", "consultant", "wfo", "remote", "hybrid"
            }
            # Use only if the prefix doesn't look like a section header, is short, and not a common job description phrase
            if (prefix and 
                prefix.lower() not in banned_headers and 
                prefix.lower() not in banned_phrases and
                len(prefix.split()) <= 3 and
                any(token in suffix for token in employment_tokens)):
                local_company_override = prefix
        # Split for Android/iOS Developer pattern
        android_section = re.search(r"Android Developer[\s\S]+?(?=iOS Developer|$)", body_text, re.IGNORECASE)
        ios_section = re.search(r"iOS Developer[\s\S]+", body_text, re.IGNORECASE)
        # Android Developer
        if android_section:
            android_text = android_section.group(0)
            job_data = extract_job_order_json(android_text, subject)
            if job_data:
                job_data["title"] = "Android Developer"
                # Prioritize LLM-extracted company name if valid
                llm_company = job_data.get("company", "").strip()
                # List of invalid company names (section headers, etc.)
                invalid_companies = [
                    "not specified", "n/a", "na", "none", "",
                    "responsibilities and duties", "responsibilities", "duties",
                    "qualifications", "requirements", "job description",
                    "skills", "experience", "description", "key skills"
                ]
                if llm_company and llm_company.lower() not in invalid_companies:
                    print(f"[DEBUG] Using LLM-extracted company name for Android: '{llm_company}'")
                    job_data["company"] = clean_company_name(llm_company)
                else:
                    if llm_company and llm_company.lower() in invalid_companies:
                        print(f"[DEBUG] Rejecting invalid LLM company '{llm_company}' for Android, using heuristic: '{local_company_override or company_name}'")
                    job_data["company"] = local_company_override or company_name
                job_data["__source_text"] = android_text
                all_job_orders.append(job_data)
        # iOS Developer
        if ios_section:
            ios_text = ios_section.group(0)
            job_data = extract_job_order_json(ios_text, subject)
            if job_data:
                job_data["title"] = "iOS Developer"
                # Prioritize LLM-extracted company name if valid
                llm_company = job_data.get("company", "").strip()
                # List of invalid company names (section headers, etc.)
                invalid_companies = [
                    "not specified", "n/a", "na", "none", "",
                    "responsibilities and duties", "responsibilities", "duties",
                    "qualifications", "requirements", "job description",
                    "skills", "experience", "description", "key skills"
                ]
                if llm_company and llm_company.lower() not in invalid_companies:
                    print(f"[DEBUG] Using LLM-extracted company name for iOS: '{llm_company}'")
                    job_data["company"] = clean_company_name(llm_company)
                else:
                    if llm_company and llm_company.lower() in invalid_companies:
                        print(f"[DEBUG] Rejecting invalid LLM company '{llm_company}' for iOS, using heuristic: '{local_company_override or company_name}'")
                    job_data["company"] = local_company_override or company_name
                job_data["__source_text"] = ios_text
                all_job_orders.append(job_data)
        # Fallback: if no split, try to split email body into multiple jobs (e.g., table format with Budget patterns)
        if not all_job_orders:
            # Try splitting the body text into multiple job sections
            body_sections = split_multiple_job_orders(body_text)
            if body_sections and len(body_sections) > 1:
                print(f"[DEBUG] Email body split into {len(body_sections)} job sections.")
                for section in body_sections:
                    if len(section) < 100:
                        continue
                    # Strip signature from each section before LLM extraction
                    section_no_sig = strip_email_signature(section)
                    job_data = extract_job_order_json(section_no_sig if section_no_sig.strip() else section, subject)
                    if job_data:
                        section_title = extract_title_from_section(section)
                        if section_title:
                            job_data["title"] = section_title
                            print(f"[DEBUG] Using section-local title for split job: '{section_title}'")

                        # For split jobs, ALWAYS use the header company name (not LLM-extracted from section)
                        # because company info is in the email header, not in each job section
                        job_data["company"] = company_name
                        print(f"[DEBUG] Using header company for split job: '{company_name}'")
                        
                        # Apply common location from header only if this job section
                        # doesn't already have its own valid location (don't clobber
                        # a good per-job location with the coarser header guess).
                        existing_loc = (job_data.get("location") or "").strip().lower()
                        if common_location and (not existing_loc or existing_loc == "not specified" or len(existing_loc) > 100):
                            job_data["location"] = common_location
                            print(f"[DEBUG] Using header location for split job: '{common_location}'")
                        
                        # Validate title - reject domain-like names or single words
                        extracted_title = (job_data.get("title") or "").strip()
                        domain_names = ["systemsinfra", "bluetooth", "hmi", "android", "ios", "java", "python", "kotlin", "flutter"]
                        is_invalid_title = (
                            not extracted_title or 
                            extracted_title.lower() == "not specified" or
                            extracted_title.lower() in domain_names or
                            len(extracted_title.split()) <= 1  # Single word titles are likely domains
                        )
                        
                        # Fallback: If title is missing/invalid, extract from first line with role keyword
                        if is_invalid_title:
                            role_keywords = ["engineer", "developer", "lead", "manager", "architect", "analyst", "consultant", "specialist", "designer", "sr ", "senior", "junior"]
                            for line in section.splitlines():
                                line_clean = line.strip()
                                if not line_clean or len(line_clean) < 5:
                                    continue
                                # Skip common description headers and domain-only lines
                                skip_words = ["responsibilities", "requirements", "skills", "qualifications", "description", "must have", "good to have", "experience required", "technical skills", "job description"]
                                if any(x in line_clean.lower() for x in skip_words):
                                    continue
                                # Skip if line is just a domain name
                                if line_clean.lower() in domain_names:
                                    continue
                                # Use the first line containing a role keyword
                                if any(rk in line_clean.lower() for rk in role_keywords):
                                    # Clean up the title (remove trailing numbers, bullets)
                                    title = re.sub(r'^\d+\.\s*', '', line_clean)  # Remove leading numbers
                                    title = re.sub(r'\s*\d+\s*$', '', title)  # Remove trailing numbers
                                    job_data["title"] = title[:80]
                                    print(f"[DEBUG] Fallback title from section: '{title[:80]}'")
                                    break
                        
                        job_data["__source_text"] = section
                        all_job_orders.append(job_data)
            else:
                # Single job order in body - strip signature before LLM extraction
                body_text_no_signature = strip_email_signature(body_text)
                print(f"[DEBUG] Signature stripped: original length={len(body_text)}, after strip={len(body_text_no_signature)}")
                print(f"[DEBUG] Text being sent to LLM (first 500 chars): {body_text_no_signature[:500]}")
                job_data = extract_job_order_json(body_text_no_signature if body_text_no_signature.strip() else body_text, subject)
                if job_data:
                    # For single-body jobs, trust the email/header company.
                    # This prevents false companies from timeout/regex fallback text fragments.
                    llm_company = (job_data.get("company") or "").strip()
                    # Prefer the globally extracted header company. Local override is only
                    # a weak fallback for specific "Company: FTE" style emails.
                    trusted_company = company_name or local_company_override
                    if trusted_company:
                        if llm_company and clean_company_name(llm_company).lower() != clean_company_name(trusted_company).lower():
                            print(
                                f"[DEBUG] Overriding extracted company '{llm_company}' with trusted header company '{trusted_company}'"
                            )
                        job_data["company"] = trusted_company

                    # Normalize common fields from fallback extraction artifacts.
                    if isinstance(job_data.get("location"), str):
                        job_data["location"] = re.sub(r"^[\-–—•\s]+", "", job_data["location"]).strip() or "not specified"
                    if isinstance(job_data.get("experience"), str):
                        job_data["experience"] = re.sub(r"^[\-–—•\s]+", "", job_data["experience"]).strip() or "not specified"
                    if isinstance(job_data.get("type"), str):
                        job_data["type"] = re.sub(r"^[\-–—•\s]+", "", job_data["type"]).strip() or "not specified"

                    # Apply common location from header only as a fallback - don't
                    # clobber a valid location the LLM already extracted for this job.
                    existing_loc = (job_data.get("location") or "").strip().lower()
                    if common_location and (not existing_loc or existing_loc == "not specified" or len(existing_loc) > 100):
                        job_data["location"] = common_location
                        print(f"[DEBUG] Using header location as fallback: '{common_location}'")
                    job_data["__source_text"] = body_text
                    all_job_orders.append(job_data)

    # --- Always process attachments for job orders ---
    if msg.is_multipart():
        print("\nProcessing attachments for job orders...")
        for part in msg.walk():
            if (
                part.get_content_maintype() == "multipart"
                or part.get("Content-Disposition") is None
            ):
                continue
            filename = part.get_filename()
            if not filename:
                continue
            filepath = os.path.join(temp_dir, filename)
            try:
                with open(filepath, "wb") as f:
                    f.write(part.get_payload(decode=True))
                text = extract_text_from_attachment(filepath)
                if not text or not text.strip():
                    print(f"Warning: Extracted no text from attachment '{filename}'. Skipping.")
                    continue
                print(f"\nProcessing attachment: {filename}")
                # Split into multiple job sections if possible
                job_sections = split_multiple_job_orders(text)
                if not job_sections:
                    job_sections = [text]
                print(f"[DEBUG] Attachment '{filename}' split into {len(job_sections)} job sections.")
                for section in job_sections:
                    if len(section) < 100:
                        continue
                    job_data = extract_job_order_json(section, subject)
                    # Prioritize LLM-extracted company name over heuristic if it's valid and specific
                    llm_company = job_data.get("company", "").strip()
                    # List of invalid company names (section headers, etc.)
                    invalid_companies = [
                        "not specified", "n/a", "na", "none", "",
                        "responsibilities and duties", "responsibilities", "duties",
                        "qualifications", "requirements", "job description",
                        "skills", "experience", "description", "key skills"
                    ]
                    if llm_company and llm_company.lower() not in invalid_companies:
                        # LLM found a specific company, use it
                        print(f"[DEBUG] Using LLM-extracted company name from attachment: '{llm_company}'")
                        job_data["company"] = clean_company_name(llm_company)
                    else:
                        # LLM didn't find company or extracted invalid one, use heuristic fallback
                        if llm_company and llm_company.lower() in invalid_companies:
                            print(f"[DEBUG] Rejecting invalid LLM company '{llm_company}' from attachment, using heuristic: '{company_name}'")
                        job_data["company"] = company_name
                    # Fallback: If title is missing or 'not specified', use first strong line as title (truncate to 60 chars)
                    if not job_data.get("title") or job_data["title"].strip().lower() == "not specified":
                        for line in section.splitlines():
                            line = line.strip()
                            # Skip generic or empty lines
                            if not line:
                                continue
                            if any(x in line.lower() for x in ["responsibilities", "requirements", "background", "description", "team", "job", "role", "client", "company"]):
                                continue
                            # Use the first strong line as title, truncate to 60 chars
                            job_data["title"] = line[:60]
                            print(f"[DEBUG] Fallback: Set title from section line: '{line[:60]}'")
                            break
                    # Keep the original section to support better description fallback later
                    job_data["__source_text"] = section
                    if is_valid_job_order(job_data):
                        all_job_orders.append(job_data)
                        print(f"[INFO] Added job order from attachment: {job_data['title']} at {job_data['company']}")
                    else:
                        print(f"[DEBUG] Skipped invalid job order from attachment: {job_data}")
            except Exception as e:
                print(f"[ERROR] Exception in attachment processing: {e}")

    # --- Insert all valid job orders from both body and attachments ---
    for i, job_data in enumerate(all_job_orders):
        # --- PATCH: Fallback for blank/short description ---
        # Log raw LLM output for this job order
        print("[LOG] Raw LLM job_data:")
        import pprint
        _log_raw = {k: v for k, v in job_data.items() if k != "__source_text"}
        pprint.pprint(_log_raw)

        desc = job_data.get("description", "").strip()
        # Only use fallback if LLM output is missing or generic
        if not desc or desc.lower() in ["not specified", "", "job description", "description"]:
            fallback_desc = None
            section_headers = [
                "responsibilities", "requirements", "key skills", "title", "position", "role", "company", "client", "location", "experience", "qualification", "about", "summary", "salary", "budget"
            ]

            # Prefer the specific source text for this job if available
            source_text = job_data.get("__source_text") or body_text
            if source_text:
                fallback_desc = extract_section_full(source_text, "Job Description", section_headers)
            if fallback_desc:
                # Remove company/salary/budget lines from the extracted section
                cleaned = sanitize_description_from_email(fallback_desc)
                if cleaned and len(cleaned) > 20:
                    print(f"[PATCH] Fallback: Using cleaned Job Description section from body.")
                    job_data["description"] = cleaned
            # If still weak/missing and we have body/attachment text, try broader cleaned text
            if not job_data.get("description") or len(job_data.get("description", "")) < 50:
                if body_text:
                    alt_desc = sanitize_description_from_email(body_text)
                    if alt_desc and len(alt_desc) > 100:
                        print(f"[PATCH] Fallback: Using cleaned email body as description.")
                        job_data["description"] = alt_desc
                # As a final attempt, if we have a source_text that's different from body_text, try cleaning it too
                if (not job_data.get("description") or len(job_data.get("description", "")) < 50) and source_text and source_text != body_text:
                    alt_desc2 = sanitize_description_from_email(source_text)
                    if alt_desc2 and len(alt_desc2) > 100:
                        print(f"[PATCH] Fallback: Using cleaned source text as description.")
                        job_data["description"] = alt_desc2
        # If LLM returned a very short description, try to expand it from the source text
        elif len(desc) < 150:
            source_text = job_data.get("__source_text") or body_text
            if source_text:
                section_headers = [
                    "responsibilities", "requirements", "key skills", "title", "position", "role", "company", "client", "location", "experience", "qualification", "about", "summary", "salary", "budget"
                ]
                expanded = extract_section_full(source_text, "Job Description", section_headers)
                if expanded:
                    cleaned = sanitize_description_from_email(expanded)
                    if cleaned and len(cleaned) > len(desc) + 100:
                        print("[PATCH] Expanded short LLM description using source section.")
                        job_data["description"] = cleaned

        # --- PATCH: Fallback for company name ---
        company_val = job_data.get("company", "").strip()
        section_headers_comp = {
            "job description", "description", "responsibilities", "requirements", "key skills",
            "title", "position", "role", "company", "client", "location", "experience",
            "qualification", "about", "summary", "not specified", "",
            "responsibilities and duties", "duties"
        }
        # Only use fallback if LLM output is missing or generic
        if not company_val or company_val.lower() in section_headers_comp:
            # Clean fallback company name
            cleaned_fallback = company_name.strip() if company_name else ""
            if cleaned_fallback.lower() in section_headers_comp:
                print(f"[PATCH] Fallback: Fallback company '{cleaned_fallback}' is a section header. Setting to 'not specified'.")
                job_data["company"] = "not specified"
            else:
                print(f"[PATCH] Fallback: Using cleaned company name '{cleaned_fallback}' for DB insert.")
                job_data["company"] = cleaned_fallback

        # --- PATCH: Sanity-check the title ---
        # Some emails have poorly-separated fields (no real newlines between
        # "Client name :", "Location:", "Position:" etc). When that happens the
        # LLM/regex extraction can end up with a "title" that is really just a
        # copied metadata label line (e.g. "Client name : Navadhiti Business
        # Consultancy Services"), while the *actual* role name gets stuck onto
        # the end of the location instead (e.g. "Karamadai QA Engineer").
        # Detect and repair both sides of that swap before we validate/insert.
        _metadata_label_re = re.compile(
            r"^\s*(client\s*name|client|company\s*name|company|requirement|req\s*id|"
            r"job\s*id|position\s*name)\s*[:\-]",
            re.IGNORECASE,
        )
        _role_phrase_re = re.compile(
            r"\b(?:(?:QA|Senior|Junior|Sr|Jr|Lead|Software|Business|Data|Systems?|"
            r"DevOps|Full[- ]?Stack|Test|Automation|Product|Project|Technical|"
            r"Network|Security|Cloud|Mobile|Frontend|Front-end|Backend|Back-end|"
            r"UI|UX|HR|Sales|Marketing|Financial|Embedded|Firmware|Hardware|"
            r"Support|Operations?|Quality|AI|ML|Java|Python|\.NET|React|Android|iOS)"
            r"\s+){0,2}(?:Engineer|Developer|Analyst|Manager|Consultant|Architect|"
            r"Lead|Specialist|Designer|Administrator|Tester|Scientist|Director|"
            r"Executive|Programmer)\b",
            re.IGNORECASE,
        )

        current_title = (job_data.get("title") or "").strip()
        title_is_bad = bool(_metadata_label_re.match(current_title))

        if title_is_bad:
            print(f"[PATCH] Title '{current_title}' looks like a metadata label, not a role - attempting recovery.")
            recovered_title = None

            # 1) Try to recover a role phrase accidentally appended to location
            loc_val = (job_data.get("location") or "").strip()
            role_match = _role_phrase_re.search(loc_val)
            if role_match:
                recovered_title = role_match.group(0).strip()
                cleaned_location = (loc_val[: role_match.start()] + loc_val[role_match.end():]).strip(" ,-\u2013\u2014")
                job_data["location"] = cleaned_location if cleaned_location else "not specified"
                print(f"[PATCH] Recovered title '{recovered_title}' from location; location cleaned to '{job_data['location']}'")

            # 2) Try re-extracting from this job's own source text
            if not recovered_title:
                source_text = job_data.get("__source_text") or body_text
                recovered_title = extract_title_from_section(source_text) or extract_title_from_body(source_text)
                if recovered_title:
                    print(f"[PATCH] Recovered title '{recovered_title}' from source text.")

            job_data["title"] = recovered_title if recovered_title else "not specified"
        elif job_data.get("location"):
            # Title looks fine - still strip a stray role phrase that may have
            # been appended to location (e.g. "Karamadai QA Engineer" -> "Karamadai").
            loc_val = job_data["location"].strip()
            role_match = _role_phrase_re.search(loc_val)
            if role_match and role_match.start() > 0:
                cleaned_location = (loc_val[: role_match.start()] + loc_val[role_match.end():]).strip(" ,-\u2013\u2014")
                if cleaned_location:
                    print(f"[PATCH] Stripped stray role phrase '{role_match.group(0).strip()}' from location '{loc_val}' -> '{cleaned_location}'")
                    job_data["location"] = cleaned_location

        # --- PATCH: Sanity-check "experience" ---
        # Same field-bleed issue as title/location: when a field label runs
        # straight into JD prose with no newline (e.g. "Experience: 0-2 Years
        # About the Role We are looking for..."), experience can end up
        # holding an entire paragraph instead of just the years range. Trim
        # it down to the years/range pattern; the full prose is already kept
        # in the description, so nothing is lost.
        if job_data.get("experience"):
            original_experience = str(job_data["experience"])
            tidied_experience = tidy_experience_value(original_experience)
            if tidied_experience != original_experience:
                print(f"[PATCH] Trimmed oversized experience value: '{original_experience[:80]}...' -> '{tidied_experience}'")
                job_data["experience"] = tidied_experience

        # Log what will be saved to ATS
        print("[LOG] Final job_data to be saved (after fallback/patch):")
        _log_final = {k: v for k, v in job_data.items() if k != "__source_text"}
        pprint.pprint(_log_final)

        # Validate title and company and skip if invalid
        if not job_data.get("title") or job_data["title"].strip().lower() == "not specified":
            print(f"[SKIP] Skipping job order: invalid title: {job_data.get('title')}")
            continue
        if not job_data.get("company") or job_data["company"].strip().lower() == "not specified":
            print(f"[SKIP] Skipping job order: invalid company: {job_data.get('company')}")
            continue

        if is_valid_job_order(job_data):
            # Rebuild the description from the LITERAL source text rather than
            # trusting whatever the LLM/regex extraction produced for it. The
            # LLM can paraphrase, summarize, or occasionally invent wording;
            # isolate_jd_narrative() only slices the original email text (no
            # rewriting), which is what guarantees the saved description has
            # zero hallucinated content - every word traces back to the email.
            source_for_description = job_data.get("__source_text") or body_text
            if source_for_description:
                literal_description = isolate_jd_narrative(strip_email_signature(source_for_description))
                literal_description = strip_redundant_metadata_fields(literal_description)
                # Final safety pass: catches anything the two lighter-weight
                # functions above miss - duplicate content (e.g. a reply
                # thread that restates the JD twice), embedded-image alt-text
                # placeholders, stray markdown-bold asterisks, structured
                # "Exp –"/"Primary Skill –"/"Positions –" metadata lines, and
                # a more robust substring-based signature check as backup in
                # case a signature marker slips past strip_email_signature.
                literal_description = sanitize_description_from_email(literal_description)
                if literal_description and literal_description.strip():
                    job_data["description"] = literal_description

            # Apply final beautification to ensure proper formatting
            if job_data.get("description"):
                job_data["description"] = beautify_description(job_data["description"])
            
            # Additional explicit log: full description before any DB truncation
            full_desc = job_data.get("description", "")
            print(f"[LOG] Description (pre-insert, len={len(full_desc)}):")
            try:
                # Print full text safely; avoid errors if it's not a string
                print(str(full_desc))
            except Exception:
                print("[WARN] Could not print full description due to encoding or type issues.")
            # Do not truncate description for DB insert; DB supports long text
            # (We still logged the full description above.)
            if job_data.get("description"):
                print(
                    f"Generating tailored interview questions for job order {i+1}..."
                )
                interview_questions = generate_interview_questions(
                    job_data["key_skills"], job_data.get("description", "")
                )
                if interview_questions:
                    job_data["Q & A"] = interview_questions
                    print(f"[DEBUG] Generated {len(interview_questions)} Q&A pairs")
                    for idx, qa in enumerate(interview_questions[:2]):
                        print(f"[DEBUG] Q&A {idx+1}: {qa.get('question', 'N/A')[:80]}...")
                else:
                    print("[WARN] No interview questions generated")
            job_key = (
                job_data["title"].strip().lower(),
                job_data["company"].strip().lower(),
                job_data.get("location", "").strip().lower(),
            )
            if job_key in inserted_jobs:
                print(f"[SKIP] Duplicate job order detected: {job_key}, skipping insert.")
                continue

            insert_joborder(job_data, db_config, owner_id)
            inserted_jobs.add(job_key)
            attachments_processed = True
            print(f"[SUCCESS] Job order inserted: {job_key}")


def update_company(company_id, company_data, conn, owner_id):
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    sql = """
    UPDATE company SET address=%s, city=%s, state=%s, zip=%s, phone1=%s, url=%s, date_modified=%s, owner=%s, entered_by=%s
    WHERE company_id=%s
    """
    params = (
        company_data.get("company_address", ""),
        company_data.get("company_city", ""),
        company_data.get("company_state", ""),
        company_data.get("company_zip", ""),
        company_data.get("company_phone1", ""),
        company_data.get("company_url", ""),
        now,
        owner_id,
        owner_id,
        company_id,
    )
    cursor = conn.cursor()
    cursor.execute(sql, params)
    conn.commit()
    cursor.close()
    print(f"Updated company {company_id} at {now}")


def update_joborder(joborder_id, job_data, conn, owner_id):
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    sql = """
    UPDATE joborder SET title=%s, type=%s, status=%s, city=%s, state=%s, date_modified=%s, owner=%s, entered_by=%s
    WHERE joborder_id=%s
    """
    params = (
        job_data.get("title", ""),
        job_data.get("type", ""),
        "Active",  # Enforce 'Active' status
        job_data.get("city", ""),
        job_data.get("state", ""),
        now,
        owner_id,
        owner_id,
        joborder_id,
    )
    cursor = conn.cursor()
    cursor.execute(sql, params)
    conn.commit()
    cursor.close()
    print(f"Updated joborder {joborder_id} at {now}")


def get_unprocessed_emails(organization):
    """Fetch all unprocessed emails for a given organization."""
    db_config = get_db_config()
    # Implementation of get_unprocessed_emails function
    pass


def mark_email_processed(email_id):
    """Mark an email as processed."""
    try:
        print(f"Marked email {email_id} as processed")
        return True
    except Exception as e:
        print(f"Error marking email as processed: {e}")
        return False


def get_email_details(email_id):
    """Fetch email details by ID.

    This is a placeholder function. In a real application, this would fetch
    the email from a database or other source.
    """
    try:
        # This function is a placeholder and should be empty.
        pass
    except Exception as e:
        print(f"Error in get_email_details: {e}")
        return None


def process_company(company_name, conn):
    """Process a company, checking if it exists and adding it if not."""
    try:
        if not company_name or company_name == "not specified":
            return None

        cursor = conn.cursor()

        # Check if company already exists
        cursor.execute(
            "SELECT company_id FROM company WHERE name = %s", (company_name,)
        )
        result = cursor.fetchone()

        if result:
            company_id = result[0]
            print(f"Company already exists with ID {company_id}")
        else:
            # Insert new company
            now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            cursor.execute(
                """
                INSERT INTO company (site_id, name, address, city, state, zip, phone1, url, 
                                   date_created, date_modified, default_company, ownertype, owner, entered_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
                (
                    1,
                    company_name,
                    "not specified",
                    "not specified",
                    "not specified",
                    "not specified",
                    "not specified",
                    "not specified",
                    now,
                    now,
                    0,
                    0,
                    1,
                    1,
                ),
            )

            company_id = cursor.lastrowid
            print(f"Inserted company: {company_name} with ID {company_id}")

        conn.commit()
        cursor.close()
        return company_id

    except Exception as e:
        print(f"Error processing company: {e}")
        return None


def insert_job_order(job_data, conn):
    """Insert job order into database."""
    try:
        cursor = conn.cursor()

        # Prepare job order data
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # Extract location from job data with robust parsing
        location = job_data.get("location", "not specified")
        # Remove any parenthetical notes e.g., "Bangalore (Work from Office ...)"
        location_clean = re.sub(r"\s*\(.*?\)", "", location).strip()
        # Split on commas; first part is city, second (if present) is state
        parts = [p.strip() for p in location_clean.split(",") if p.strip()]
        city = parts[0] if parts else ""
        state = parts[1] if len(parts) > 1 else ""
        # Auto‑fill state if missing using city‑state map (CSV) or LLM fallback
        if city and (not state or state.lower() == "not specified"):
            try:
                import csv
                from pathlib import Path
                csvp = Path('config') / 'city_state_map.csv'
                city_state_map = {}
                if csvp.exists():
                    with csvp.open(encoding="utf-8") as fh:
                        for r in csv.DictReader(fh):
                            c = (r.get("city") or "").strip().lower()
                            s = (r.get("state") or "").strip()
                            if c and s:
                                city_state_map[c] = s
                city_lc = city.lower()
                if city_lc in city_state_map:
                    state = city_state_map[city_lc]
                    logging.info(f"Auto-filled state for city {city}: {state}")
                else:
                    # LLM fallback for state inference
                    inferred_state = infer_state_for_city(city)
                    if inferred_state:
                        state = inferred_state
                        logging.info(f"LLM-inferred state for {city}: {state}")
                    else:
                        logging.warning(f"Could not determine a valid state for '{city}' - will use 'not specified'.")
            except Exception as e:
                logging.warning(f"Could not auto-fill state for city {city}: {e}")


        # Convert key_skills to string if it's a list
        key_skills = job_data.get("key_skills", [])
        if isinstance(key_skills, list):
            key_skills = ", ".join(key_skills)

        cursor.execute(
            """
            INSERT INTO joborder (title, type, status, city, state, description, 
                                 date_created, date_modified, entered_by, site_id, 
                                 is_hot, public, company_id, owner)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
            (
                job_data.get("title", "not specified"),
                job_data.get("type", "H"),
                "Active",  # Enforce 'Active' status
                city,
                state,
                job_data.get("description", "not specified"),
                now,
                now,
                1,  # entered_by
                1,  # site_id
                0,  # is_hot
                0,  # public
                job_data.get("company_id"),
                1,  # owner
            ),
        )

        joborder_id = cursor.lastrowid
        conn.commit()
        cursor.close()

        print(f"Successfully inserted job order with ID {joborder_id}")
        return True

    except Exception as e:
        print(f"Error inserting job order: {e}")
        return False


def validate_extracted_fields(job_data, jd_text, subject=None):
    jd_lower = jd_text.lower() if jd_text else ""
    subject_lower = subject.lower() if subject else ""

    # More flexible validation for title - check if key parts appear
    if job_data.get("title"):
        title_lower = job_data["title"].lower()
        # Check if key parts of the title appear in the JD or subject
        title_words = [
            word for word in title_lower.split() if len(word) > 2
        ]  # Skip short words like "the", "and"
        if title_words:
            # If at least 50% of significant words appear, keep the title
            matching_words = sum(
                1 for word in title_words if word in jd_lower or word in subject_lower
            )
            if matching_words < len(title_words) * 0.5:  # Less than 50% match
                print(
                    f"Warning: Title '{job_data['title']}' may not be accurate, but keeping it for processing"
                )
                # Don't clear the title, just warn

    # More flexible validation for company - check if key parts appear
    if job_data.get("company"):
        company_lower = job_data["company"].lower()
        if company_lower not in jd_lower and company_lower not in subject_lower:
            # Check if key parts of company name appear
            company_words = [word for word in company_lower.split() if len(word) > 2]
            if company_words:
                matching_words = sum(
                    1
                    for word in company_words
                    if word in jd_lower or word in subject_lower
                )
                if matching_words < len(company_words) * 0.5:
                    print(
                        f"Warning: Company '{job_data['company']}' may not be accurate, but keeping it for processing"
                    )
                    # Don't clear the company, just warn

    # Keep key_skills that appear in the JD or subject
    if job_data.get("key_skills"):
        job_data["key_skills"] = [
            k
            for k in job_data["key_skills"]
            if k.lower() in jd_lower or k.lower() in subject_lower
        ]

    # Keep description if it has substantial content
    if job_data.get("description"):
        desc = job_data["description"].lower()
        if len(desc) < 50:  # Very short descriptions might be invalid
            print(
                f"Warning: Description is very short ({len(desc)} chars), but keeping it"
            )

    return job_data


def extract_title_and_company_from_subject(subject):
    # Example: "Deloitte-DLTJP00045102-.NET Azure"
    company = ""
    title = ""
    m = re.match(r"([^-]+)-[^-]+-(.+)", subject)
    if m:
        company = m.group(1).strip()
        title = m.group(2).strip()
    else:
        parts = subject.split("-")
        if len(parts) > 1:
            company = parts[0].strip()
            title = "-".join(parts[1:]).strip()
    return title, company


def extract_company_and_title(email_body):
    import re

    # Try multiple patterns for company extraction (including Client)
    company_patterns = [
        r"Client\s*:\s*(.+)",           # Client: marlabs
        r"Client Name\s*:\s*(.+)",      # Client Name: marlabs
        r"Company\s*:\s*(.+)",          # Company: marlabs
        r"Company name\s*:\s*(.+)",     # Company name: marlabs
    ]

    #Try multiple patterns for title extraction (robust: colon, hyphen, en dash, em dash)
    title_patterns = [
        # Most specific patterns first - match "Title - " format exactly at line start
        r"^Title\s*-\s*(.+?)(?:\n|$)",  # "Title - LTSS Learning admin analyst"
        r"^Job Title\s*-\s*(.+?)(?:\n|$)",
        r"^Position\s*-\s*(.+?)(?:\n|$)",
        r"^Role\s*-\s*(.+?)(?:\n|$)",
        # Then try with colon
        r"^Title\s*:\s*(.+?)(?:\n|$)",
        r"^Job Title\s*:\s*(.+?)(?:\n|$)",
        r"^Position\s*:\s*(.+?)(?:\n|$)",
        r"^Role\s*:\s*(.+?)(?:\n|$)",
        # Less specific patterns with optional prefix
        r"(Job Title|Title|Position|Role)\s*[:\-\u2013\u2014]\s*(.+)",
        r"(Job Title|Title|Position|Role)\s*[–—-]\s*(.+)",  # Unicode en/em dash or hyphen
        # Add pattern specifically for "Position Name" format
        r"Position\s+Name\s*[:\-\u2013\u2014]\s*(.+)",
    ]

    company = "not specified"
    title = "not specified"

    # Try to find company
    for pattern in company_patterns:
        company_match = re.search(pattern, email_body, re.IGNORECASE | re.MULTILINE)
        if company_match:
            company = company_match.group(1).strip()
            # Clean up company name - remove URLs, extra whitespace
            company = re.sub(r"\s*(?:www\.|http)[^\s]*", "", company).strip()
            print(f"[DEBUG] Found company '{company}' using pattern: {pattern}")
            break

    # Try to find title
    for pattern in title_patterns:
        title_match = re.search(pattern, email_body, re.IGNORECASE | re.MULTILINE)
        if title_match:
            # For patterns with 2 groups, extract group(2); for patterns with 1 group, extract group(1)
            if title_match.lastindex >= 2:
                title = title_match.group(2).strip()
            else:
                title = title_match.group(1).strip()
            # Clean up the title - remove trailing periods, extra whitespace, newlines
            title = re.sub(r'\s+', ' ', title).strip()
            title = title.rstrip('.')
            print(f"[DEBUG] Found title '{title}' using pattern: {pattern}")
            break

    print(
        f"[DEBUG] extract_company_and_title result: company='{company}', title='{title}'"
    )
    return company, title


def close_expired_job_orders(db_config):
    """Automatically close job orders that have exceeded their duration (default 60 days)."""
    conn = None
    try:
        conn = connect_db(db_config)
        if not conn:
            return
        
        cursor = conn.cursor()
        
        # Update jobs to 'Closed' if they are 'Active' and their age in days is greater than their duration.
        # Since duration is a varchar, we safely cast it, or fallback to 60 if it's not a valid number.
        sql = """
            UPDATE joborder 
            SET status = 'Closed', date_modified = NOW()
            WHERE status = 'Active' 
            AND DATEDIFF(NOW(), date_created) > COALESCE(CAST(NULLIF(duration, '') AS UNSIGNED), 60)
        """
        cursor.execute(sql)
        updated_count = cursor.rowcount
        conn.commit()
        
        if updated_count > 0:
            print(f"[INFO] Automatically closed {updated_count} expired job orders.")
            
    except Exception as e:
        print(f"[ERROR] Failed to close expired job orders: {e}")
    finally:
        if conn and conn.is_connected():
            cursor.close()
            conn.close()


def main():
    """Main function to run the script."""
    parser = argparse.ArgumentParser(
        description="Process job requirements from emails."
    )
    parser.add_argument(
        "organization",
        help="The organization to process emails for (e.g., 'screatives').",
    )
    args = parser.parse_args()

    # Initialize LLM based on configuration.
    # NOTE: Do NOT abort the run if this fails. Every function that actually
    # calls the LLM (extract_job_order_json, insert_joborder, insert_job_order,
    # generate_interview_questions) already has its own try/except and falls
    # back to regex-based extraction (simple_regex_job_extraction /
    # extract_company_and_title / extract_skills). Aborting here used to skip
    # ATS insertion entirely whenever both Ollama servers were unreachable.
    try:
        _ensure_llm_initialized()
        logging.info(f"LLM initialized successfully for job requirements processing")
    except ValueError as e:
        # Clean error message for configuration issues (e.g. missing config keys)
        print(f"\n{str(e)}")
        logging.warning(
            f"LLM configuration issue: {str(e)}. "
            f"Continuing with regex-based fallback extraction only."
        )
    except Exception as e:
        print(f"\nError initializing LLM: {str(e)}")
        logging.warning(
            f"LLM initialization failed: {str(e)}. "
            f"Continuing with regex-based fallback extraction only (no LLM calls will succeed this run)."
        )

    db_config = get_db_config()
    if not db_config:
        print(
            f"No database configuration found for organization '{args.organization}'."
        )
        return

    # Automatically close any job orders that have exceeded their duration
    close_expired_job_orders(db_config)

    process_job_emails(db_config, args.organization)


if __name__ == "__main__":
    main()