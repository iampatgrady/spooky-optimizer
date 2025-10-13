# Use an official lightweight Python image.
FROM python:3.11-slim

# Set environment variables for best practices:
# 1. PYTHONUNBUFFERED: Prevents Python from buffering stdout/stderr, ensuring logs
#    appear in real-time in Cloud Run's log viewer.
# 2. APP_HOME: Defines a consistent home directory for the application.
ENV PYTHONUNBUFFERED True
ENV APP_HOME /app
WORKDIR $APP_HOME

#
# Install system dependencies required for building Python packages with C extensions.
# 'build-essential' includes the 'gcc' compiler.
# We update apt, install the tools, and then clean up to keep the image small.
#
RUN apt-get update && \
    apt-get install -y build-essential && \
    rm -rf /var/lib/apt/lists/*

# Copy the requirements file and install the dependencies.
# This pip install command will now succeed because 'gcc' is available.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy the rest of the application code from the build context (the ./api directory).
COPY . .

# Run the web service on container startup using a production-grade server.
# The bind to 0.0.0.0 is the correct, explicit way to listen on all interfaces.
CMD exec gunicorn --bind 0.0.0.0:$PORT --workers 1 --threads 8 --timeout 0 main:app