import json
import requests
from pathlib import Path
from dotenv import load_dotenv
from datasets import Dataset
from ragas import evaluate, EvaluationDataset
from ragas.metrics import (
    Faithfulness,
    ResponseRelevancy,  # Replaces answer_relevancy in v0.2+
    ContextRelevance,   # Singular 'ContextRelevance' in v0.2+
)
from langchain_openrouter import ChatOpenRouter
from light_embed import TextEmbedding
from langchain_core.embeddings import Embeddings
from ragas.llms import LangchainLLMWrapper
from ragas.embeddings import LangchainEmbeddingsWrapper
from ragas.run_config import RunConfig

# ==========================================
# 1. CONFIGURATION
# ==========================================

load_dotenv()

# Use temperature=0 for consistent evaluation judging
model = ChatOpenRouter(
    model="nvidia/nemotron-3-ultra-550b-a55b:free",
    temperature=0,
)
llm = LangchainLLMWrapper(model)

API_URL = "http://localhost:8000"
TEST_FILE = Path(__file__).parent / "rag_pipeline_golden_dataset.json"

# ==========================================
# 2. EVALUATION MODELS
# ==========================================

class RagasEmbeddings(Embeddings):
    def __init__(self):
        self.model_name = "onnx-models/all-MiniLM-L6-v2-onnx"
        self.encoder = TextEmbedding(model_name_or_path=self.model_name)
        self.model = self.model_name

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors = self.encoder.encode(texts)
        return [
            v.tolist() if hasattr(v, "tolist") else list(v)
            for v in vectors
        ]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


embedding_object = RagasEmbeddings()
embeddings = LangchainEmbeddingsWrapper(embedding_object)

# ==========================================
# 3. LOAD TEST CASES
# ==========================================

with open(TEST_FILE, "r", encoding="utf-8") as file:
    test_cases = json.load(file)

# ==========================================
# 4. API HELPER FUNCTIONS
# ==========================================

def ask_question(url, question):
    response = requests.post(
        f"{API_URL}/evaluate/answer",
        json={
            "url": url,
            "question": question,
            "session_id": "1234"
        },
        timeout=60
    )
    response.raise_for_status()

    data = response.json()
    answer = data["answer"]
    contexts = data.get("context", [])

    if isinstance(contexts, str):
        contexts = [contexts]
    elif contexts is None:
        contexts = []

    return answer, contexts

# ==========================================
# 5. RUN TEST CASES
# ==========================================

rows = []

for number, case in enumerate(test_cases, start=1):
    url = case["url"]
    question = case["user_input"]
    ground_truth = case["reference"]

    print(f"\nTest {number}/{len(test_cases)}: {question}")

    try:
        answer, contexts = ask_question(url, question)
        rows.append({
            "user_input": question,
            "response": answer,
            "retrieved_contexts": contexts,
            "reference": ground_truth
        })
        print("Answer received successfully")

    except Exception as error:
        print(f"Test failed: {error}")
        rows.append({
            "user_input": question,
            "response": "",
            "retrieved_contexts": [],
            "reference": ground_truth
        })

# ==========================================
# 6. RUN RAGAS EVALUATION
# ==========================================

if not rows:
    raise RuntimeError("No test cases were processed")

valid_rows = [
    row for row in rows
    if row["response"] and row["retrieved_contexts"]
]

if not valid_rows:
    raise RuntimeError("No successful test cases with answers and contexts")

# EvaluationDataset.from_list is the native Ragas v0.2+ format (Dataset also works)
eval_dataset = EvaluationDataset.from_list(valid_rows)

# Instantiate metric classes directly with only the models each metric requires
metrics = [
    Faithfulness(llm=llm),
    ResponseRelevancy(llm=llm, embeddings=embeddings),
    ContextRelevance(llm=llm),
]

# Optional: OpenRouter free-tier models often have strict rate limits.
# Adjust max_workers (e.g., 1 or 2) if you hit HTTP 429 rate-limit errors.
run_config = RunConfig(max_workers=2, timeout=10)

results = evaluate(
    dataset=eval_dataset,
    metrics=metrics,
    run_config=run_config,
)

# ==========================================
# 7. SAVE RESULTS
# ==========================================

results_df = results.to_pandas()

results_df.to_csv(path_or_buf=f"/results/ragas_pipeline_results.csv", index=False, encoding="utf-8-sig")

print("\n========== RAGAS RESULTS ==========")
print(results_df)

print("\n========== AVERAGE SCORES ==========")
print(results_df.mean(numeric_only=True))

print("\nResults saved to ragas_results.csv")
