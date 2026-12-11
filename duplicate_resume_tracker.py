import requests
import json
import smtplib
import hashlib
import re
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, timedelta
import logging
from conn_ats import MySQLConnectionPool

class DuplicateResumeTracker:
    def __init__(self, db_host, db_user, db_pass, db_name):
        self.db_host = db_host
        self.db_user = db_user
        self.db_pass = db_pass
        self.db_name = db_name

        # LLM endpoint and model - Use LLM Config Manager and llm_config.properties
        try:
            from llm_config_manager import get_llm, get_llm_config
            self.llm = get_llm()
            llm_cfg = get_llm_config()
            self.logger = logging.getLogger("duplicate_tracker")
            self.logger.info(f"Using LLM Provider: {llm_cfg.get_provider()} (from llm_config.properties)")
        except Exception as e:
            self.llm = None
            self.logger = logging.getLogger("duplicate_tracker")
            self.logger.warning(f"LLM Config Manager not available or llm_config.properties missing: {e}")

        # Email settings
        self.smtp_server = "smtp.gmail.com"
        self.smtp_port = 587
        self.sender_email = "jobs@mlopssol.com"
        self.sender_password = "puhe xvhb nith bdup"
        self.notification_email = "preetham@mlopssol.com"

        # Setup logging
        self.logger = logging.getLogger("duplicate_tracker")
        self.logger.setLevel(logging.INFO)
        if not self.logger.handlers:
            log_format = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
            file_handler = logging.FileHandler('duplicate_tracker.log', encoding='utf-8')
            file_handler.setFormatter(log_format)
            console_handler = logging.StreamHandler()
            console_handler.setFormatter(log_format)
            self.logger.addHandler(file_handler)
            self.logger.addHandler(console_handler)

    def get_db_connection(self):
        """Get database connection using connection pool."""
        try:
            return MySQLConnectionPool(self.db_host, self.db_user, self.db_pass, self.db_name).get_connection()
        except Exception as e:
            self.logger.error(f"Database connection failed: {e}")
            return None

    def is_ats_user(self, email):
        """Check if the email exists in the ATS user table."""
        conn = self.get_db_connection()
        if not conn:
            return False
        try:
            cursor = conn.cursor(buffered=True)
            sql = "SELECT user_id FROM user WHERE email = %s"
            cursor.execute(sql, (email,))
            result = cursor.fetchone()
            cursor.close()
            return bool(result)
        except Exception as e:
            self.logger.error(f"Error checking ATS user: {e}")
            return False
        finally:
            if conn:
                conn.close()

    # Cost calculation and tracking fully removed.

    def check_duplicate_resume(self, email_id, resume_text, resume_name, ai_first_name=None, ai_last_name=None, ai_email=None):
        """Check if resume is a duplicate by comparing with existing candidates (email only)."""
        conn = self.get_db_connection()
        if not conn:
            self.logger.error("Failed to get database connection for duplicate check")
            return None, None
        try:
            cursor = conn.cursor(buffered=True)
            resume_hash = hashlib.md5(resume_text.encode('utf-8')).hexdigest()
            existing_candidate = None
            candidate_created_at = None
            
            # 1. Try AI-extracted email
            if ai_email:
                self.logger.info(f"Checking duplicate with AI-extracted email: {ai_email}")
                sql = """
                SELECT c.candidate_id, c.first_name, c.last_name, c.email1, c.email2, c.date_created, c.date_modified,
                       u.first_name as owner_first_name, u.last_name as owner_last_name
                FROM candidate c 
                LEFT JOIN user u ON c.owner = u.user_id
                WHERE c.email1 = %s OR c.email2 = %s
                LIMIT 1
                """
                cursor.execute(sql, (ai_email, ai_email))
                result = cursor.fetchone()
                if result:
                    existing_candidate = {
                        'candidate_id': result[0],
                        'first_name': result[1],
                        'last_name': result[2],
                        'email1': result[3],
                        'email2': result[4],
                        'date_created': result[5],
                        'date_modified': result[6],
                        'owner_first_name': result[7],
                        'owner_last_name': result[8]
                    }
                    self.logger.info(f"Found existing candidate via AI email: {result[0]} - {result[1]} {result[2]}, Owner: {result[7]} {result[8]}")
                else:
                    self.logger.info(f"No existing candidate found with AI email: {ai_email}")
            
            # 2. Fallback: Try emails in resume text
            if not existing_candidate:
                email_pattern = r'[\w\.-]+@[\w\.-]+\.\w+'
                emails_in_resume = re.findall(email_pattern, resume_text)
                self.logger.info(f"Extracted {len(emails_in_resume)} emails from resume text: {emails_in_resume[:3]}")  # Log first 3
                if emails_in_resume:
                    for email in emails_in_resume:
                        sql = """
                        SELECT c.candidate_id, c.first_name, c.last_name, c.email1, c.email2, c.date_created, c.date_modified,
                               u.first_name as owner_first_name, u.last_name as owner_last_name
                        FROM candidate c 
                        LEFT JOIN user u ON c.owner = u.user_id
                        WHERE c.email1 = %s OR c.email2 = %s
                        LIMIT 1
                        """
                        cursor.execute(sql, (email, email))
                        result = cursor.fetchone()
                        if result:
                            existing_candidate = {
                                'candidate_id': result[0],
                                'first_name': result[1],
                                'last_name': result[2],
                                'email1': result[3],
                                'email2': result[4],
                                'date_created': result[5],
                                'date_modified': result[6],
                                'owner_first_name': result[7],
                                'owner_last_name': result[8]
                            }
                            self.logger.info(f"Found existing candidate via text email {email}: {result[0]} - {result[1]} {result[2]}, Owner: {result[7]} {result[8]}")
                            break
            
            if not existing_candidate:
                self.logger.info(f"No duplicate found for resume: {resume_name}")
            
            cursor.close()
            return existing_candidate, resume_hash
        except Exception as e:
            self.logger.error(f"Error checking for duplicate resume: {e}")
            return None, None
        finally:
            if conn:
                conn.close()

    def record_duplicate(self, sender_email, resume_name, existing_candidate):
        """Record duplicate resume in the database, counting ALL duplicates per sender_email."""
        conn = self.get_db_connection()
        if not conn:
            return False
        try:
            cursor = conn.cursor(buffered=True)
            existing_candidate_name = f"{existing_candidate['first_name']} {existing_candidate['last_name']}"
            existing_candidate_email = existing_candidate['email1'] or existing_candidate['email2']
            # Use sender_email as the key for duplicate counting
            sender_email_key = (sender_email or '').strip().lower()
            
            # First, get the current total duplicate count for this sender across ALL candidates
            total_count_sql = "SELECT SUM(duplicate_counter) FROM dup_resume_cost WHERE email_id = %s"
            cursor.execute(total_count_sql, (sender_email_key,))
            total_count_result = cursor.fetchone()
            current_total_count = total_count_result[0] if total_count_result and total_count_result[0] else 0
            
            # The new global counter for this sender (increments with every duplicate)
            new_global_counter = current_total_count + 1
            
            # Check if this specific (sender_email, existing_candidate_email) already has a record
            check_sql = "SELECT id, duplicate_counter FROM dup_resume_cost WHERE email_id = %s AND existing_candidate_email = %s"
            cursor.execute(check_sql, (sender_email_key, existing_candidate_email))
            existing_record = cursor.fetchone()
            
            if existing_record:
                # Update existing record for this specific candidate
                record_id, current_counter = existing_record
                new_counter = current_counter + 1
                update_sql = """
                UPDATE dup_resume_cost 
                SET duplicate_counter = %s,
                    updated_at = CURRENT_TIMESTAMP,
                    resume_name = %s,
                    existing_candidate_name = %s
                WHERE id = %s
                """
                cursor.execute(update_sql, (
                    new_counter,
                    resume_name,
                    existing_candidate_name,
                    record_id
                ))
                self.logger.info(f"Updated duplicate record for {existing_candidate_name}. Candidate-specific count: {new_counter}, Total sender duplicates: {new_global_counter}")
            else:
                # Insert new record for this candidate
                insert_sql = """
                INSERT INTO dup_resume_cost 
                (email_id, resume_name, existing_candidate_name, existing_candidate_email, duplicate_counter)
                VALUES (%s, %s, %s, %s, %s)
                """
                cursor.execute(insert_sql, (
                    sender_email_key,
                    resume_name,
                    existing_candidate_name,
                    existing_candidate_email,
                    1
                ))
                self.logger.info(f"Created new duplicate record for {existing_candidate_name}. Candidate-specific count: 1, Total sender duplicates: {new_global_counter}")
            
            conn.commit()
            cursor.close()
            
            # Return the global counter (total duplicates from this sender)
            return new_global_counter
        except Exception as e:
            self.logger.error(f"Error recording duplicate: {e}")
            return False
        finally:
            if conn:
                conn.close()

    def send_duplicate_notification(self, email_id, resume_name, existing_candidate, duplicate_counter, sender_email=None, sender_name=None):
        """Send email notification about duplicate resume to both admin and sender."""
        try:
            # Use sender_email if provided, otherwise fall back to email_id
            display_sender_email = sender_email if sender_email else email_id
            display_sender_name = sender_name if sender_name else "Not Specified"
            
            # Create message
            msg = MIMEMultipart()
            msg['From'] = self.sender_email
            msg['Subject'] = f"Duplicate Resume Alert - {display_sender_email} (Counter: {duplicate_counter})"
            candidate_name = f"{existing_candidate['first_name']} {existing_candidate['last_name']}"
            candidate_email = existing_candidate['email1'] or existing_candidate['email2']
            
            # Get owner/recruiter name
            owner_name = "Not Assigned"
            if existing_candidate.get('owner_first_name') and existing_candidate.get('owner_last_name'):
                owner_name = f"{existing_candidate['owner_first_name']} {existing_candidate['owner_last_name']}"
            elif existing_candidate.get('owner_first_name'):
                owner_name = existing_candidate['owner_first_name']
            
            body = f"""
            <html>
            <body>
                <h2>Duplicate Resume Detection Alert</h2>
                <p><strong>Date:</strong> {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>
                <h3>Duplicate Details:</h3>
                <ul>
                    <li><strong>Sender Name:</strong> {display_sender_name}</li>
                    <li><strong>Sender Email:</strong> {display_sender_email}</li>
                    <li><strong>Resume Name:</strong> {resume_name}</li>
                    <li><strong>Duplicate Counter:</strong> {duplicate_counter}</li>
                </ul>
                <h3>Existing Candidate Details:</h3>
                <ul>
                    <li><strong>Candidate Name:</strong> {candidate_name}</li>
                    <li><strong>Candidate Email:</strong> {candidate_email}</li>
                    <li><strong>Candidate ID:</strong> {existing_candidate['candidate_id']}</li>
                    <li><strong>Owner/Recruiter:</strong> {owner_name}</li>
                </ul>
                <p><em>This is an automated notification from the ATS system.</em></p>
            </body>
            </html>
            """
            msg.attach(MIMEText(body, 'html'))
            # Set up recipients: sender in To, admin in CC
            to_recipients = []
            cc_recipients = [self.notification_email]
            # Add sender to To field if they are an ATS user and not admin
            if sender_email:
                sender_email = sender_email.strip().lower()
                admin_email = self.notification_email.strip().lower()
                if sender_email != admin_email and self.is_ats_user(sender_email):
                    to_recipients.append(sender_email)
                    self.logger.info(f"Sender {sender_email} is an ATS user, adding to To field")
                else:
                    self.logger.info(f"Sender {sender_email} is not an ATS user or is admin, sending to admin only")
            # If no To recipients (sender not ATS user), send to admin in To field
            if not to_recipients:
                to_recipients = [self.notification_email]
                cc_recipients = []
                self.logger.info(f"No valid sender, sending notification to admin only")
            # Set To and CC fields
            msg['To'] = ', '.join(to_recipients)
            if cc_recipients:
                msg['Cc'] = ', '.join(cc_recipients)
            # Send email
            server = smtplib.SMTP(self.smtp_server, self.smtp_port)
            server.starttls()
            server.login(self.sender_email, self.sender_password)
            text = msg.as_string()
            # Send to all recipients (To + CC)
            all_recipients = to_recipients + cc_recipients
            server.sendmail(self.sender_email, all_recipients, text)
            server.quit()
            self.logger.info(f"Duplicate notification sent - To: {', '.join(to_recipients)}, CC: {', '.join(cc_recipients)}")
            return True
        except Exception as e:
            self.logger.error(f"Error sending duplicate notification: {e}")
            return False

    def process_resume_for_duplicates(self, email_id, resume_text, resume_name, ai_response, ai_first_name=None, ai_last_name=None, ai_email=None, sender_email=None):
        """Main method to process resume and check for duplicates."""
        try:
            # Helper to check for invalid/dummy emails
            def is_invalid_email(email):
                if not email:
                    return True
                email_lc = str(email).strip().lower()
                return (
                    email_lc == 'not specified' or
                    email_lc == 'not specified'.lower() or
                    email_lc == '' or
                    email_lc.startswith('noemail_') or
                    email_lc.endswith('@noemail.local')
                )

            # If both candidate emails are missing/dummy, skip duplicate check
            if is_invalid_email(email_id) and (not ai_email or is_invalid_email(ai_email)):
                self.logger.info("Candidate email is missing, 'not specified', or dummy; skipping duplicate check and proceeding to add to ATS.")
                return False, None, None

            # If the email is a dummy (noemail_xxx@noemail.local), also skip duplicate logic
            if (email_id and is_invalid_email(email_id)) or (ai_email and is_invalid_email(ai_email)):
                self.logger.info("Dummy or invalid email detected; skipping duplicate logic.")
                return False, None, None

            # Check for duplicates using AI-extracted info if available
            existing_candidate, resume_hash = self.check_duplicate_resume(
                email_id, resume_text, resume_name, ai_first_name=ai_first_name, ai_last_name=ai_last_name, ai_email=ai_email
            )
            # If found, check if the existing candidate's email is also invalid/dummy
            if existing_candidate:
                self.logger.info(f"===== DUPLICATE CHECK START for candidate ID: {existing_candidate.get('candidate_id')} =====")
                existing_email = (existing_candidate.get('email1') or existing_candidate.get('email2') or '').strip().lower()
                if is_invalid_email(existing_email):
                    self.logger.info("Existing candidate email is missing, 'not specified', or dummy; skipping duplicate notification and record.")
                    return False, None, None

                # Check if existing candidate is older than 3 months - if so, ignore duplicate
                self.logger.info("Starting 3-month age check...")
                try:
                    dc = existing_candidate.get('date_created')
                    if dc:
                        # Calculate date 3 months ago
                        three_months_ago = datetime.now() - timedelta(days=90)
                        
                        # Convert date_created to datetime if it's not already
                        candidate_date = None
                        if isinstance(dc, str):
                            # Try multiple date formats
                            for fmt in ['%Y-%m-%d %H:%M:%S', '%Y-%m-%d', '%Y/%m/%d %H:%M:%S', '%Y/%m/%d']:
                                try:
                                    candidate_date = datetime.strptime(dc, fmt)
                                    break
                                except ValueError:
                                    continue
                        else:
                            # It's already a datetime object
                            candidate_date = dc
                        
                        if candidate_date:
                            # Calculate age in days
                            age_days = (datetime.now() - candidate_date).days
                            self.logger.info(f"Candidate date_created: {dc}, Age: {age_days} days, Threshold: 90 days")
                            
                            # If candidate is older than 3 months (90 days), ignore duplicate
                            if age_days > 90:
                                self.logger.info(f"Existing candidate created on {dc} is {age_days} days old (older than 90 days). Ignoring duplicate and proceeding to add to ATS.")
                                return False, None, None
                            else:
                                self.logger.info(f"Duplicate found; candidate date_created is {dc} ({age_days} days old, within 90 days). Proceeding to record and notify.")
                        else:
                            self.logger.warning(f"Could not parse date_created: {dc}. Proceeding with duplicate notification.")
                    else:
                        self.logger.warning("date_created is None or empty. Proceeding with duplicate notification.")
                except Exception as e:
                    self.logger.warning(f"Error in date_created check: {e}. Proceeding with duplicate notification.")
                
                # Use sender_email for duplicate tracking, not candidate email
                sender_email_clean = None
                try:
                    if sender_email:
                        sender_email_clean = sender_email
                    else:
                        # Extract email from "Name <email@example.com>" format or return as-is
                        sender_email_clean = email_id
                        if '<' in email_id and '>' in email_id:
                            import re
                            match = re.search(r'<([^>]+)>', email_id)
                            if match:
                                sender_email_clean = match.group(1)
                except Exception:
                    sender_email_clean = sender_email or email_id

                self.logger.info(f"Duplicate detected for candidate email {ai_email or email_id}. Existing candidate: {existing_candidate['first_name']} {existing_candidate['last_name']}. Sender email: {sender_email_clean}")
                
                # Record duplicate using sender_email (who sent it), not candidate email
                duplicate_counter = self.record_duplicate(sender_email_clean, resume_name, existing_candidate)
                if duplicate_counter:
                    # Send notification to sender_email (the person who sent the resume)
                    self.send_duplicate_notification(sender_email_clean, resume_name, existing_candidate, duplicate_counter, sender_email=sender_email_clean)
                    self.logger.info(f"Duplicate processed successfully. Counter: {duplicate_counter}. Sender: {sender_email_clean}")
                    return True, existing_candidate, None
                else:
                    self.logger.error("Failed to record duplicate")
                    return False, None, None
            else:
                self.logger.info(f"No duplicate detected for email {email_id}")
                return False, None, None
        except Exception as e:
            self.logger.error(f"Error processing resume for duplicates: {e}")
            return False, None, None