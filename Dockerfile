# Use an official lightweight Python image.
FROM python:3.11-slim

# Set the working directory in the container
WORKDIR /app

#
# --- NEW SECTION ---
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

# Copy the application code into the container.
COPY . .

# Run the web service on container startup.
CMD exec gunicorn --bind 0.0.0.0:$PORT --workers 1 --threads 8 --timeout 0 main:app