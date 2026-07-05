import os
import yaml
import requests
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from bs4 import BeautifulSoup
from duckduckgo_search import DDGS

app = FastAPI(title="Personal Assistant Hub")

# Ensure static and templates directories exist
os.makedirs("static", exist_ok=True)
os.makedirs("templates", exist_ok=True)
app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")

# Load environment configs
CONFIG_PATH = os.getenv("CONFIG_PATH", "/app/config/config.yaml")
RAG_SERVICE_URL = os.getenv("RAG_SERVICE_URL", "http://rag-service:8001")
AUTOMATION_SERVICE_URL = os.getenv(
    "AUTOMATION_SERVICE_URL", "http://automation-service:8002"
)


def get_config():
    if not os.path.exists(CONFIG_PATH):
        # Fallback to local default if it doesn't exist
        return {
            "ollama": {
                "base_url": "http://ollama:11434",
                "model": "llama3",
            },
            "web_search": {"max_pages": 3},
        }
    with open(CONFIG_PATH, "r") as f:
        return yaml.safe_load(f)


class ChatRequest(BaseModel):
    message: str
    use_rag: bool = False
    use_automation: bool = False
    use_web_search: bool = False


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse(request=request, name="index.html")



@app.post("/api/chat")
def chat(payload: ChatRequest):
    config = get_config()
    ollama_cfg = config.get("ollama", {})
    ollama_url = ollama_cfg.get("base_url", "http://ollama:11434")
    model = ollama_cfg.get("model", "llama3")

    if payload.use_automation:
        # Route to Automation Agent
        try:
            r = requests.post(
                f"{AUTOMATION_SERVICE_URL}/agent",
                json={"message": payload.message},
                timeout=300,
            )
            if r.status_code == 200:
                return r.json()
            else:
                return {"response": f"Automation Agent returned error: {r.text}"}
        except Exception as e:
            return {"response": f"Failed to connect to Automation Service: {str(e)}"}

    elif payload.use_rag:
        # Route to RAG Service
        try:
            r = requests.post(
                f"{RAG_SERVICE_URL}/query", json={"query": payload.message}, timeout=180
            )
            if r.status_code == 200:
                return r.json()
            else:
                return {"response": f"RAG Service returned error: {r.text}"}
        except Exception as e:
            return {"response": f"Failed to connect to RAG Service: {str(e)}"}

    elif payload.use_web_search:
        # Generate search query, perform search, crawl pages, summarize
        max_pages = config.get("web_search", {}).get("max_pages", 3)
        search_query = payload.message

        # Generate search query using Ollama
        try:
            search_prompt = (
                f"Generate a short, precise search engine query to find information answering this question: '{payload.message}'. "
                f"Do not write any introductory text, descriptions, or quotes. Output ONLY the query string."
            )
            r = requests.post(
                f"{ollama_url}/api/generate",
                json={"model": model, "prompt": search_prompt, "stream": False},
                timeout=180,
            )
            if r.status_code == 200:
                generated = r.json().get("response", "").strip()
                # Clean up any surrounding quotes
                search_query = generated.strip('"').strip("'").strip()
        except Exception as e:
            print(f"Error generating search query: {e}. Defaulting to original prompt.")

        # Search Web
        links = []
        search_error = None

        def do_search(query, num_results):
            """Perform DuckDuckGo search using the library."""
            try:
                ddgs = DDGS()
                results = list(ddgs.text(query, max_results=num_results))
                print(
                    f"[WebSearch] Query: '{query}', Results: {len(results)}, Keys: {list(results[0].keys()) if results else 'N/A'}"
                )
                return results
            except Exception as e:
                print(
                    f"[WebSearch] Search failed for '{query}': {type(e).__name__}: {e}"
                )
                return None

        def do_search_fallback(query, num_results):
            """Fallback: scrape DuckDuckGo HTML search results directly."""
            try:
                search_url = "https://html.duckduckgo.com/html/"
                resp = requests.post(
                    search_url,
                    data={"q": query},
                    headers={
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                    },
                    timeout=150,
                )
                if resp.status_code != 200:
                    print(
                        f"[WebSearch Fallback] HTTP {resp.status_code} for query: '{query}'"
                    )
                    return None

                soup = BeautifulSoup(resp.text, "html.parser")
                results = []
                for result in soup.select(".result"):
                    title_tag = result.select_one(".result__a")
                    snippet_tag = result.select_one(".result__snippet")
                    if not title_tag:
                        continue
                    href = title_tag.get("href", "")
                    # DuckDuckGo HTML wraps links in a redirect; extract actual URL
                    if "uddg=" in href:
                        from urllib.parse import unquote, urlparse, parse_qs

                        parsed = urlparse(href)
                        qs = parse_qs(parsed.query)
                        href = unquote(qs.get("uddg", [href])[0])
                    title = title_tag.get_text(strip=True)
                    snippet = snippet_tag.get_text(strip=True) if snippet_tag else ""
                    if href and href.startswith("http"):
                        results.append({"title": title, "href": href, "body": snippet})
                    if len(results) >= num_results:
                        break
                print(f"[WebSearch Fallback] Query: '{query}', Results: {len(results)}")
                return results if results else None
            except Exception as e:
                print(
                    f"[WebSearch Fallback] Failed for '{query}': {type(e).__name__}: {e}"
                )
                return None

        # Try 1: Use the LLM-generated search query with library
        results = do_search(search_query, max_pages)
        if results:
            links = results
        else:
            if results is None:
                search_error = "DuckDuckGo search raised an exception"

        # Try 2: Use the original user message with library
        if not links and search_query != payload.message:
            results = do_search(payload.message, max_pages)
            if results:
                links = results
                search_query = payload.message
                search_error = None
            elif results is None:
                search_error = "DuckDuckGo search raised an exception on retry"

        # Try 3: Fallback HTML scraping with generated query
        if not links:
            results = do_search_fallback(search_query, max_pages)
            if results:
                links = results
                search_error = None

        # Try 4: Fallback HTML scraping with original message
        if not links and search_query != payload.message:
            results = do_search_fallback(payload.message, max_pages)
            if results:
                links = results
                search_query = payload.message
                search_error = None

        # Try 5: Simplify by removing question prefixes
        if not links:
            simplified = payload.message
            for prefix in [
                "what is the",
                "what is",
                "what are the",
                "what are",
                "how to",
                "how do i",
                "where is",
                "who is",
                "when is",
                "when was",
            ]:
                if simplified.lower().startswith(prefix):
                    simplified = simplified[len(prefix) :].strip()
                    break
            if (
                simplified
                and simplified != search_query
                and simplified != payload.message
            ):
                results = do_search_fallback(simplified, max_pages)
                if results:
                    links = results
                    search_query = simplified
                    search_error = None

        if not links:
            error_detail = (
                f" (Error: {search_error})"
                if search_error
                else " (The search library returned empty results - this may be a network/rate-limit issue from inside Docker)"
            )
            return {
                "response": f"I performed a web search for '{search_query}' but found no results.{error_detail}"
            }

        # Scrape Pages
        scraped_context = []
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36"
        }
        for item in links:
            url = item.get("href") or item.get("link", "")
            title = item.get("title", "")
            if not url:
                continue
            try:
                resp = requests.get(url, headers=headers, timeout=8)
                if resp.status_code == 200:
                    soup = BeautifulSoup(resp.text, "html.parser")
                    for s in soup(["script", "style", "nav", "footer", "header"]):
                        s.decompose()
                    paragraphs = [p.get_text().strip() for p in soup.find_all("p")]
                    page_text = "\n".join([p for p in paragraphs if p])[
                        :1500
                    ]  # truncate to prevent token overflow
                    if page_text:
                        scraped_context.append(
                            f"Source: {title} ({url})\nContent:\n{page_text}"
                        )
            except Exception as e:
                print(f"Failed to scrape {url}: {e}")

        if not scraped_context:
            return {
                "response": f"I found results but was unable to retrieve readable content from any of the sites for query: '{search_query}'."
            }

        # Summarize information via LLM
        context_str = "\n\n---\n\n".join(scraped_context)
        citations = "\n\n**Sources:**\n" + "\n".join(
            [
                f"- [{item.get('title', 'Link')}]({item.get('href') or item.get('link', '')})"
                for item in links
            ]
        )

        prompt = (
            f"Web Search Context:\n{context_str}\n\n"
            f"Question: {payload.message}\n\n"
            f"Instructions: Answer the user's question accurately using ONLY the provided web search context. "
            f"Be detailed, format with markdown, and compile a cohesive response. Cite sources where appropriate."
        )

        try:
            r = requests.post(
                f"{ollama_url}/api/generate",
                json={"model": model, "prompt": prompt, "stream": False},
                timeout=180,
            )
            if r.status_code == 200:
                ai_response = r.json().get("response", "").strip()
                return {"response": f"{ai_response}{citations}"}
            else:
                # Fallback: return raw scraped content if LLM fails
                fallback = "\n\n".join([ctx[:500] for ctx in scraped_context[:2]])
                return {
                    "response": f"⚠️ Could not summarize via LLM (status {r.status_code}). Here's what I found:\n\n{fallback}{citations}"
                }
        except Exception as e:
            # Fallback: return raw scraped content if Ollama is unreachable
            fallback = "\n\n".join([ctx[:500] for ctx in scraped_context[:2]])
            return {
                "response": (
                    f"⚠️ Ollama is not reachable for summarization ({str(e)}). "
                    f"Here's the raw search result:\n\n{fallback}{citations}\n\n---\n"
                    f"*To fix: set `OLLAMA_HOST=0.0.0.0` and restart Ollama so it listens on all interfaces.*"
                )
            }

    else:
        # Route directly to local Ollama
        try:
            url = f"{ollama_url}/api/generate"
            r = requests.post(
                url,
                json={"model": model, "prompt": payload.message, "stream": False},
                timeout=180,
            )
            if r.status_code == 200:
                return {"response": r.json().get("response", "")}
            else:
                return {
                    "response": f"Ollama returned error status {r.status_code}: {r.text}. Please make sure you have pulled the model '{model}' using 'ollama pull {model}'."
                }
        except Exception as e:
            return {
                "response": (
                    f"Could not connect to Ollama at {ollama_url}. "
                    "Make sure Ollama is running on your host machine, "
                    "accessible, and that you have started it. Error details: " + str(e)
                )
            }


# --- RAG Proxy Endpoints ---


@app.post("/api/rag/ingest")
def rag_ingest():
    try:
        r = requests.post(f"{RAG_SERVICE_URL}/ingest", timeout=180)
        return r.json()
    except Exception as e:
        raise HTTPException(
            status_code=503, detail=f"RAG Service unavailable: {str(e)}"
        )


@app.get("/api/rag/status")
def rag_status():
    try:
        r = requests.get(f"{RAG_SERVICE_URL}/status", timeout=180)
        return r.json()
    except Exception as e:
        raise HTTPException(
            status_code=503, detail=f"RAG Service unavailable: {str(e)}"
        )

class RAGQueryRequest(BaseModel):
    query: str


@app.post("/api/rag/query")
def rag_query(payload: RAGQueryRequest):
    try:
        r = requests.post(
            f"{RAG_SERVICE_URL}/query",
            json=payload.model_dump(),
            timeout=180,
        )

        if r.status_code == 200:
            return r.json()

        raise HTTPException(
            status_code=r.status_code,
            detail=r.text,
        )

    except Exception as e:
        raise HTTPException(
            status_code=503,
            detail=f"RAG Service unavailable: {str(e)}",
        )



# --- Automation Proxy Endpoints ---


@app.get("/api/todo")
def get_todo():
    try:
        r = requests.get(f"{AUTOMATION_SERVICE_URL}/todo", timeout=180)
        return r.json()
    except Exception as e:
        raise HTTPException(
            status_code=503, detail=f"Automation Service unavailable: {str(e)}"
        )


class TodoCreate(BaseModel):
    title: str
    description: str = ""
    due_date: str = ""
    priority: int = 1


@app.post("/api/todo")
def create_todo(todo: TodoCreate):
    try:
        r = requests.post(
            f"{AUTOMATION_SERVICE_URL}/todo", json=todo.model_dump(), timeout=180
        )
        return r.json()
    except Exception as e:
        raise HTTPException(
            status_code=503, detail=f"Automation Service unavailable: {str(e)}"
        )


class TodoUpdate(BaseModel):
    title: str
    description: str = ""
    due_date: str = ""
    priority: int = 1
    completed: bool = False


@app.put("/api/todo/{todo_id}")
def update_todo(todo_id: int, todo: TodoUpdate):
    try:
        r = requests.put(
            f"{AUTOMATION_SERVICE_URL}/todo/{todo_id}",
            json=todo.model_dump(),
            timeout=180,
        )
        return r.json()
    except Exception as e:
        raise HTTPException(
            status_code=503, detail=f"Automation Service unavailable: {str(e)}"
        )


@app.delete("/api/todo/{todo_id}")
def delete_todo(todo_id: int):
    try:
        r = requests.delete(f"{AUTOMATION_SERVICE_URL}/todo/{todo_id}", timeout=180)
        return r.json()
    except Exception as e:
        raise HTTPException(
            status_code=503, detail=f"Automation Service unavailable: {str(e)}"
        )


@app.get("/api/news")
def get_news():
    try:
        r = requests.get(f"{AUTOMATION_SERVICE_URL}/news", timeout=180)
        return r.json()
    except Exception as e:
        raise HTTPException(
            status_code=503, detail=f"Automation Service unavailable: {str(e)}"
        )


@app.post("/api/prioritize")
def prioritize():
    try:
        r = requests.post(f"{AUTOMATION_SERVICE_URL}/prioritize", timeout=180)
        return r.json()
    except Exception as e:
        raise HTTPException(
            status_code=503, detail=f"Automation Service unavailable: {str(e)}"
        )
