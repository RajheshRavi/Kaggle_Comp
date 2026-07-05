# Dockerized Modular Personal Assistant Application

A modular, dockerized personal assistant application in Python. The system utilizes a local Ollama instance running on the host PC for LLM-based intelligence and is split into three core microservices communicating via REST APIs.

## Architecture

The application is structured as a set of containerized microservices:

1. **Main Orchestrator & Dashboard (`main-app/`)**: The user interface and entry point. It serves a glassmorphic dashboard (FastAPI + Vanilla CSS/JS) and routes user chat messages to Ollama or the RAG service. It also interacts with the Automation service.
2. **RAG Search Service (`rag-service/`)**: Manages the local vector database (ChromaDB) for personal documents. It reads text, markdown, PDF, or Word files, embeds them using Ollama's API dynamically, and feeds matching context back to the LLM during queries.
3. **Automation Service (`automation-service/`)**: Manages a SQLite checklist (to-do list), crawls RSS news feeds (Google News RSS), uses Ollama to summarize news articles, and leverages the LLM to analyze the user's todo list to generate prioritizations and step-by-step action plans.

---

## Prerequisites

Before running the application, make sure you have:

1. **Docker Desktop** installed and running on your system.
2. **Ollama** running locally on your host PC.
   - Download it from [ollama.com](https://ollama.com).
   - Ensure you pull the model specified in `config/config.yaml` (default is `llama3`):
     ```bash
     ollama pull llama3
     ```
   - Make sure Ollama is accessible from docker containers. In Docker Desktop for Windows, containers reach the host using `http://host.docker.internal:11434`.

---

## Getting Started

### 1. Configure the Application
Open `config/config.yaml` and verify the settings:
- `ollama.model`: Set this to the model you pulled locally (e.g. `llama3`, `mistral`, `gemma`).
- `ollama.base_url`: The address of your local Ollama server (usually `http://host.docker.internal:11434` for Docker Desktop).

### 2. Populate Documents (Optional)
Drop any documents (`.txt`, `.md`, `.pdf`, `.docx`) you want the AI to remember into the `./rag-documents` directory in this workspace.

### 3. Spin Up the Stack
We provide a `Makefile` with standard command shortcuts. Run:

```bash
# Build the containers
make build

# Start the services in the background
make up
```

If you don't have `make` installed on Windows, you can run the commands directly in your shell:
```bash
docker compose build
docker compose up -d
```

### 4. Access the Dashboard
Once the containers are running, open your web browser and navigate to:
```
http://localhost:8000
```
Here you can chat with the assistant, see indexed files, trigger RAG scans, manage tasks, and view AI prioritizations or news summaries.

---

## Available Operations (Makefile Commands)

- `make build`: Re-builds all Docker images.
- `make up`: Runs the multi-container stack in the background.
- `make down`: Stops the running containers.
- `make restart`: Restarts all services.
- `make logs`: View real-time log output from all services.
- `make watch`: Starts Docker Compose in hot-reloading file watch mode. Any modifications to Python backend source files, HTML templates, or CSS stylesheets will immediately sync to running containers, and updates to `requirements.txt` will trigger automatic image rebuilds.
- `make clean`: Stops containers and deletes database volumes (wiping the vector store and todo database).

---

## How to Add New Features (Adding Modules)

The system is designed to make extending capabilities simple. To add a new agent or service (e.g., an "Email Integration" service or "Weather Scheduler"):

### Step 1: Create the Module Folder
Create a new directory (e.g., `email-service/`). Inside it, create:
1. `Dockerfile`: Define a Python runner base (you can copy from `automation-service/Dockerfile`).
2. `requirements.txt`: Define your dependencies.
3. `main.py`: Set up a FastAPI server exposing REST endpoints (e.g. `GET /emails/check`).

### Step 2: Register in Docker Compose
Open `docker-compose.yml` and append the new service:
```yaml
  email-service:
    build:
      context: ./email-service
      dockerfile: Dockerfile
    container_name: personal_assistant_email
    ports:
      - "8003:8003"
    volumes:
      - ./config:/app/config:ro
    environment:
      - CONFIG_PATH=/app/config/config.yaml
    extra_hosts:
      - "host.docker.internal:host-gateway"
    restart: unless-stopped
```

### Step 3: Link in Main Application
1. In `main-app/main.py`, read the environment variable for the new service:
   ```python
   EMAIL_SERVICE_URL = os.getenv("EMAIL_SERVICE_URL", "http://email-service:8003")
   ```
2. Add proxy endpoints in `main.py` to route frontend requests to the new service.
3. In `main-app/templates/index.html`, add a tab button to the sidebar navigation and a matching container panel.
4. In `main-app/static/js/app.js`, add event listeners to fetch and display the data from your new endpoints!
