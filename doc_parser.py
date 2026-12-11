import logging
import subprocess
import docx
import os

# Configure logging
logging.basicConfig(level=logging.INFO)

def extract_text_from_word(file_path):
    """
    Extract text from Word document (.doc or .docx)
    """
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
        return None

def extract_text_from_doc(file_path):
    """
    Extract text from .doc file using antiword
    """
    try:
        logging.info(f"Extracting text from .doc file: {file_path}")
        # Use antiword to convert .doc to text
        result = subprocess.run(['antiword', file_path], capture_output=True, text=True, check=True)
        if result.stdout:
            logging.info(f"Successfully extracted text from .doc file: {file_path}")
            return result.stdout
        else:
            logging.warning(f"No text extracted from .doc file: {file_path}")
            return None
    except subprocess.CalledProcessError as e:
        logging.error(f"Error running antiword on .doc file {file_path}: {e}")
        logging.error(f"antiword stderr: {e.stderr}")
        return None
    except Exception as e:
        logging.error(f"Error extracting text from .doc file {file_path}: {e}")
        return None

def extract_text_from_docx(file_path):
    """
    Extract text from .docx file
    """
    try:
        logging.info(f"Extracting text from .docx file: {file_path}")
        doc = docx.Document(file_path)
        text = []
        for paragraph in doc.paragraphs:
            text.append(paragraph.text)
        return '\n'.join(text)
    except Exception as e:
        logging.error(f"Error extracting text from .docx file {file_path}: {e}")
        return None 