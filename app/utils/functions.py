import datetime
import time

def date_to_unix(date_str, fmt='%Y-%m-%d %H:%M:%S'):
    """Converts a date string to a Unix timestamp integer."""
    dt = datetime.datetime.strptime(date_str, fmt)
    return int(time.mktime(dt.timetuple()))

def unix_to_date(unix_ts):
    """Converts a Unix timestamp to a formatted date string."""
    # Convert unix timestamp to local date time
    return datetime.datetime.fromtimestamp(unix_ts).strftime('%Y-%m-%d %H:%M:%S')