#!/bin/bash
# Start Ollama server in the background
ollama serve &

# Wait for Ollama to be ready
echo "Waiting for Ollama server to start..."
for i in $(seq 1 30); do
    if curl -s http://localhost:11434/api/tags > /dev/null 2>&1; then
        echo "Ollama server is ready."
        break
    fi
    sleep 1
done

# Read model name from config.yaml
CONFIG_FILE="${CONFIG_PATH:-/app/config/config.yaml}"
MODEL="llama3"  # default fallback
if [ -f "$CONFIG_FILE" ]; then
    PARSED_MODEL=$(grep "model:" "$CONFIG_FILE" | head -1 | sed 's/.*model:[[:space:]]*//;s/^"//;s/"$//' | tr -d '[:space:]')
    if [ -n "$PARSED_MODEL" ]; then
        MODEL="$PARSED_MODEL"
    fi
fi

echo "Checking if model '$MODEL' is available..."
if ! ollama list | grep -q "$MODEL"; then
    echo "Pulling model '$MODEL'... (this may take a while on first run)"
    if ollama pull "$MODEL"; then
        echo "Model '$MODEL' pulled successfully."
    else
        echo "ERROR: Failed to pull model '$MODEL'."
        echo "This may be due to TLS/certificate issues (corporate proxy/firewall)."
        echo "The server will still start, but chat will not work until the model is available."
        echo "You can manually pull by running: docker exec -it personal_assistant_ollama ollama pull $MODEL"
    fi
else
    echo "Model '$MODEL' is already available."
fi

# Keep the container running by waiting on the background process
wait
