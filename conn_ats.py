import traceback
import mysql.connector
from mysql.connector import pooling
import logging

class MySQLConnectionPool:
    def __init__(self, host, user, password, database, pool_size=5):
        self.host = host
        self.user = user
        self.password = password
        self.database = database
        self.pool_size = pool_size
        self.db_pool = None
        # Create a logger
        self.logger = logging.getLogger("mysql_connection_pool")
        self.logger.setLevel(logging.DEBUG)

        # Create a log file handler
        log_file_handler = logging.FileHandler('mysql_connection.log')

        # Create a log format
        log_format = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
        log_file_handler.setFormatter(log_format)

        # Add the log file handler to the logger
        self.logger.addHandler(log_file_handler)

    def create_connection_pool(self):
        try:
            self.db_pool = mysql.connector.pooling.MySQLConnectionPool(
                pool_name="mysql_pool",
                pool_size=self.pool_size,
                host=self.host,
                user=self.user,
                password=self.password,
                database=self.database
            )
            self.logger.debug("Connection pool created successfully")
        except Exception as e:
            self.logger.error(f"Error creating connection pool: {str(e)}")
            self.logger(traceback.print_exc())

    def get_connection(self):
        try:
            if self.db_pool is None:
                self.create_connection_pool()

            return self.db_pool.get_connection()
        except Exception as e:
            self.logger.error(f"Error getting a database connection: {str(e)}")
            self.logger(traceback.print_exc())

            return None

    def close_pool(self):
        try:
            if self.db_pool:
                self.db_pool.close()
                self.logger.debug("Connection pool closed")
        except Exception as e:
            self.logger.error(f"Error closing connection pool: {str(e)}")
            self.logger(traceback.print_exc())


    def trace(func):
        def wrapper(*args, **kwargs):
            try:
                self.logger.debug(f"Calling {func.__name__} with args: {args}, kwargs: {kwargs}")
                result = func(*args, **kwargs)
                self.logger.debug(f"{func.__name__} returned: {result}")
                return result
            except Exception as e:
                self.logger.error(f"Exception in {func.__name__}: {str(e)}")
                raise
        return wrapper

def get_db_config():
    """Get database configuration."""
    return {
        'host': 'localhost',
        'user': 'ajay',
        'password': 'Donotchange_123',
        'database': 'ats',
        'raise_on_warnings': True,
        'autocommit': False
    }

def connect_db():
    """Connect to the database."""
    try:
        config = get_db_config()
        print(f"[DEBUG] Using database: {config['database']}")
        conn = mysql.connector.connect(**config)
        return conn
    except Exception as e:
        print(f"Error connecting to database: {e}")
        return None

""" 
if __name__ == "__main__":
    # Replace these values with your MySQL server details
    host = 'localhost'
    user = 'atsadmin'
    password = 'admin123'
    database = 'opencats'
    
    # Create an instance of the MySQLConnectionPool class
    connection_pool = MySQLConnectionPool(host, user, password, database)

    # Get a database connection from the pool
    connection = connection_pool.get_connection()

    if connection:
        try:
            # Perform database operations here
            cursor = connection.cursor()
            cursor.execute("SELECT * FROM candidate limit 10")
            result = cursor.fetchall()
            print(result)
        finally:
            # Release the connection back to the pool
            connection.close()

    # Close the connection pool when done
    connection_pool.close_pool()

"""