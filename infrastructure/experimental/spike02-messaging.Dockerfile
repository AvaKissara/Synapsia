FROM python:3.14.2-slim

# Experimental candidate versions, not a fully locked production dependency set.
RUN pip install --no-cache-dir 'SQLAlchemy==2.0.58' 'psycopg[binary]==3.3.9' 'pika==1.5.1'
