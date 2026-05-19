import logging
import sys

def get_custom_logger(name: str) -> logging.Logger:
    """
    Creates and returns a custom logger with a stream handler that outputs to stdout.
    This ensures logs are visible in the terminal/console.
    """
    logger = logging.getLogger(name)
    
    # If the logger already has handlers, don't add more to avoid duplicate logs
    if not logger.handlers:
        logger.setLevel(logging.INFO)
        
        # Create a console handler
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(logging.INFO)
        
        # Define the format for the logs
        # Example output: 2023-10-27 10:00:00 - app.routers.v1.predictions - INFO - [User: 123] Message
        formatter = logging.Formatter(
            '%(asctime)s - %(name)s - %(levelname)s - %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S'
        )
        console_handler.setFormatter(formatter)
        
        # Add the handler to the logger
        logger.addHandler(console_handler)
        
    return logger
