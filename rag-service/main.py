import os
import yaml
import requests
import pypdf
import docx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import chromadb

app = FastAPI(title="RAG Search Service")

CONFIG_PATH = os.getenv("CONFIG_PATH", "/app/config/config.yaml")

def get_config():
    if not os.path.exists(CONFIG_PATH):
        return {
            "ollama": {
                "base_url": "http://host.docker.internal:11434",
                "model": "llama3"
            },
            "rag": {
                "source_directory": "/app/documents",
                "db_directory": "/app/chroma_db",
                "chunk_size": 1000,
                "chunk_overlap": 200
            }
        }
    with open(CONFIG_PATH, "r") as f:
        return yaml.safe_load(f)

# Custom Embedding Function talking to local Ollama
class OllamaEmbeddingFunction(chromadb.EmbeddingFunction):
    def __init__(self, base_url, model):
        self.base_url = base_url
        self.model = model
        self.dim = 4096  # Default dimension for Llama3
        try:
            # Query embedding endpoint once to find actual dimension dynamically
            r = requests.post(
                f"{self.base_url}/api/embeddings",
                json={"model": self.model, "prompt": "initialize"},
                timeout=180
            )
            if r.status_code == 200:
                self.dim = len(r.json()["embedding"])
        except Exception:
            print("Warning: Could not connect to Ollama to determine embedding dimension. Defaulting to 4096.")

    def __call__(self, input: chromadb.Documents) -> chromadb.Embeddings:
        embeddings = []
        for text in input:
            try:
                r = requests.post(
                    f"{self.base_url}/api/embeddings",
                    json={"model": self.model, "prompt": text},
                    timeout=180
                )
                if r.status_code == 200:
                    embeddings.append(r.json()["embedding"])
                else:
                    embeddings.append([0.0] * self.dim)
            except Exception:
                embeddings.append([0.0] * self.dim)
        return embeddings

# Initialize ChromaDB client and collection
def get_db():
    config = get_config()
    db_dir = config["rag"].get("db_directory", "/app/chroma_db")
    ollama_cfg = config.get("ollama", {})
    ollama_url = ollama_cfg.get("base_url", "http://host.docker.internal:11434")
    model = ollama_cfg.get("model", "llama3")

    os.makedirs(db_dir, exist_ok=True)
    chroma_client = chromadb.PersistentClient(path=db_dir)
    emb_fn = OllamaEmbeddingFunction(ollama_url, model)
    collection = chroma_client.get_or_create_collection(
        name="assistant_docs",
        embedding_function=emb_fn
    )
    return collection

def parse_file(file_path):
    ext = os.path.splitext(file_path)[1].lower()
    text = ""
    if ext in [".txt", ".md"]:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            text = f.read()
    elif ext == ".pdf":
        try:
            reader = pypdf.PdfReader(file_path)
            for page in reader.pages:
                t = page.extract_text()
                if t:
                    text += t + "\n"
        except Exception as e:
            print(f"Error parsing PDF {file_path}: {e}")
    elif ext == ".docx":
        try:
            doc = docx.Document(file_path)
            text = "\n".join([p.text for p in doc.paragraphs])
        except Exception as e:
            print(f"Error parsing DOCX {file_path}: {e}")
    return text.strip()

def chunk_text(text, chunk_size, chunk_overlap):
    chunks = []
    if not text:
        return chunks
    start = 0
    while start < len(text):
        end = start + chunk_size
        chunks.append(text[start:end])
        start += chunk_size - chunk_overlap
    return chunks

class QueryRequest(BaseModel):
    query: str

@app.post("/ingest")
def ingest_documents():
    config = get_config()
    source_dir = config["rag"].get("source_directory", "/app/documents")
    chunk_size = config["rag"].get("chunk_size", 1000)
    chunk_overlap = config["rag"].get("chunk_overlap", 200)

    if not os.path.exists(source_dir):
        os.makedirs(source_dir, exist_ok=True)

    collection = get_db()
    
    # Simple re-indexing strategy: recreate database content
    try:
        # Get list of existing IDs
        existing = collection.get()
        if existing and existing["ids"]:
            collection.delete(ids=existing["ids"])
    except Exception as e:
        print(f"Collection deletion error: {e}")

    files = [f for f in os.listdir(source_dir) if os.path.isfile(os.path.join(source_dir, f))]
    indexed_files = []
    chunk_id_counter = 0

    for filename in files:
        file_path = os.path.join(source_dir, filename)
        text = parse_file(file_path)
        if not text:
            continue

        chunks = chunk_text(text, chunk_size, chunk_overlap)
        
        ids = []
        documents = []
        metadatas = []

        for i, chunk in enumerate(chunks):
            chunk_id_counter += 1
            ids.append(f"doc_{chunk_id_counter}")
            documents.append(chunk)
            metadatas.append({"source": filename, "chunk_index": i})

        if ids:
            collection.add(
                ids=ids,
                documents=documents,
                metadatas=metadatas
            )
            indexed_files.append(filename)

    return {
        "status": "success",
        "message": f"Successfully parsed and indexed {len(indexed_files)} files into ChromaDB.",
        "files": indexed_files,
        "total_chunks": chunk_id_counter
    }

@app.post("/query")
def query_documents(payload: QueryRequest):
    config = get_config()
    ollama_cfg = config.get("ollama", {})
    ollama_url = ollama_cfg.get("base_url", "http://host.docker.internal:11434")
    model = ollama_cfg.get("model", "llama3")

    collection = get_db()
    
    # Check if DB has items
    count = collection.count()
    if count == 0:
        return {"response": "The vector database is empty. Please add files to the 'rag-documents' folder and scan them first."}

    # Search for top 3 matching chunks
    try:
        results = collection.query(
            query_texts=[payload.query],
            n_results=min(3, count)
        )
    except Exception as e:
        return {"response": f"Error querying vector database: {str(e)}"}

    context_chunks = results.get("documents", [[]])[0]
    sources = results.get("metadatas", [[]])[0]

    if not context_chunks:
        return {"response": "No matching context found in indexed documents."}

    # Build prompt
    context_str = "\n---\n".join(context_chunks)
    sources_str = ", ".join(list(set([s["source"] for s in sources if s])))
    
    prompt = (
        f"Context from local files:\n{context_str}\n\n"
        f"Question: {payload.query}\n\n"
        f"Instructions: Answer the user's question accurately using ONLY the provided local context files. "
        f"If the answer cannot be found in the context, clearly state that you do not know based on the provided documents. "
        f"Cite the source files if helpful (Files: {sources_str})."
    )

    try:
        r = requests.post(f"{ollama_url}/api/generate", json={
            "model": model,
            "prompt": prompt,
            "stream": False
        }, timeout=180)
        if r.status_code == 200:
            ai_response = r.json().get("response", "")
            return {"response": f"{ai_response}\n\n[Sources: {sources_str}]"}
        else:
            return {"response": f"Ollama error: status code {r.status_code}"}
    except Exception as e:
        return {"response": f"Failed to connect to local Ollama service: {str(e)}"}

@app.get("/status")
def get_status():
    config = get_config()
    source_dir = config["rag"].get("source_directory", "/app/documents")
    
    files = []
    if os.path.exists(source_dir):
        files = [f for f in os.listdir(source_dir) if os.path.isfile(os.path.join(source_dir, f))]

    try:
        collection = get_db()
        total_chunks = collection.count()
    except Exception:
        total_chunks = 0

    return {
        "total_files": len(files),
        "files": files,
        "total_chunks": total_chunks
    }
