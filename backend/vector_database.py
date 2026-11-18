import hashlib
from pinecone import Pinecone
import os
from langsmith import traceable
from time import perf_counter
def get_pinecone_index():
    pc = Pinecone(
        api_key=os.environ["PINECONE_API_KEY"]
    )

    return pc.Index("webby-chat")


''' Using Pinecone as a vector database to store and retrieve chunks of text data. The `store_chunks` function takes a URL and a list of text chunks, generates unique IDs for each chunk, and uploads them to the Pinecone index in batches. The `retrieve_chunks` function allows searching for relevant chunks based on a question, returning the top K results filtered by the specified URL. The `video_chunks_exist` function checks if any chunks exist for a given URL in the Pinecone index. we're using pince code because it is a vector database that allows us to store and retrieve chunks of text data efficiently. It provides a simple API for upserting and searching documents, making it easy to integrate into our application. Additionally, Pinecone's support for embeddings allows us to perform semantic searches, which is useful for retrieving relevant chunks based on the meaning of the text rather than just keyword matching. Overall, using Pinecone helps us manage and query large amounts of text data effectively.'''
def store_chunks(url: str, chunks: list[str]):
    records = []

    for i, chunk in enumerate(chunks):
        chunk_id = hashlib.sha256(
            f"{url}::{i}".encode("utf-8")
        ).hexdigest()

        records.append({
            "_id": chunk_id,
            "chunk_text": chunk,
            "url": url,
            "chunk_index": i,
        })

    batch_size = 90

    for start in range(0, len(records), batch_size):
        batch = records[start:start + batch_size]

        get_pinecone_index().documents.upsert(
            namespace="webby-chat",
            documents=batch,
        )

        print(
            f"Uploaded {min(start + batch_size, len(records))}"
            f"/{len(records)} chunks"
        )

    return len(records)



@traceable(name="Pinecode_retrieval", run_type="retriever")
def retrieve_chunks(question: str, top_k: int, url: str):
    if not question or not question.strip():
        raise ValueError("The search query cannot be empty.")
    question = str(question)

    results = get_pinecone_index().documents.search(
        namespace="webby-chat",
        top_k=top_k,
        score_by=[
            {
                "type": "embed",
                "field": "chunk_text",
                "query": question,
            }
        ],
        filter={
            "url": {"$eq": url}
        },
        include_fields=["chunk_text", "url"],
    )

    data = []

    for doc in results.matches:
        data.append({
            "text": doc.get("chunk_text", ""),
            "score": doc.score,
            "id": doc.id,
        })

    return data

def video_chunks_exist(url: str) -> bool:
    try:
        response = get_pinecone_index().documents.fetch(
            namespace="webby-chat",
            filter={"url": {"$eq": url}},
            include_fields=["url"],
            limit=1,
        )

        return bool(response.documents)

    except Exception as error:
        print(f"Pinecone existence check failed: {error}")
        raise
