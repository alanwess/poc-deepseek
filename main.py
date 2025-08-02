from fastapi import FastAPI, UploadFile, File, Form
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from typing import List, Optional
from uuid import UUID
from datetime import datetime
import pytesseract
from PIL import Image
import fitz
import io
import uvicorn
from pymongo import MongoClient
from transformers import pipeline
import torch

app = FastAPI(title="Resume Submition Analyzer",
              description="Processa múltiplos currículos em PDF ou imagem, gerando resumos ou respostas a perguntas contextuais via LLM",
              version="1.0.0")

mongo_client = MongoClient("mongodb://localhost:27017")
db = mongo_client["talent_match"]
logs_collection = db["logs"]

qa_pipeline = pipeline(
    "question-answering",
    model="deepseek-ai/DeepSeek-R1-Distill-Qwen-1.5B",
    revision="main",
    device=0 if torch.cuda.is_available() else -1
)

summarizer = pipeline(
    "summarization",
    model="facebook/bart-large-cnn",
    revision="main",
    device=0 if torch.cuda.is_available() else -1
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def extract_text_from_pdf(file_bytes: bytes) -> str:
    doc = fitz.open(stream=file_bytes, filetype="pdf")
    text = ""
    for page in doc:
        text += page.get_text()
    return text

def extract_text_from_image(file_bytes: bytes) -> str:
    image = Image.open(io.BytesIO(file_bytes))
    return pytesseract.image_to_string(image)

def summarize_text(text: str) -> str:
    chunks = [text[i:i+1000] for i in range(0, len(text), 1000)]
    summaries = [summarizer(chunk)[0]['summary_text'] for chunk in chunks if chunk.strip()]
    return " ".join(summaries)

def answer_query(texts: List[str], query: str) -> List[dict]:
    results = []
    for idx, text in enumerate(texts):
        result = qa_pipeline(question=query, context=text)
        results.append({
            "cv_index": idx,
            "response": result['answer'],
            "score": result['score']
        })
    return sorted(results, key=lambda x: x['score'], reverse=True)

@app.post("/analyse")
async def analisar_curriculos(
    files: List[UploadFile] = File(...),
    query: Optional[str] = Form(None),
    request_id: UUID = Form(...),
    user_id: str = Form(...)
):
    textos = []
    nomes = []
    for file in files:
        content = await file.read()
        if file.filename.lower().endswith(".pdf"):
            text = extract_text_from_pdf(content)
        else:
            text = extract_text_from_image(content)
        textos.append(text)
        nomes.append(file.filename)

    if query:
        resposta = answer_query(textos, query)
        resultado = {
            "query": query,
            "responses": resposta
        }
    else:
        sumarios = [summarize_text(texto) for texto in textos]
        resultado = {
            "summary": [
                {"name_file": nomes[i], "summary": sumarios[i]} for i in range(len(sumarios))
            ]
        }

    logs_collection.insert_one({
        "request_id": str(request_id),
        "user_id": user_id,
        "timestamp": datetime.utcnow(),
        "query": query,
        "result": resultado
    })

    return JSONResponse(content=resultado)

if __name__ == "__main__":
    print('GPU (Placa de vídeo): ', torch.cuda.get_device_name(0))
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)