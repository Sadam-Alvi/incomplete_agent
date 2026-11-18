import json
import sys
from pathlib import Path
from dotenv import load_dotenv
from datasets import Dataset
from ragas import evaluate
from ragas.metrics import (
    faithfulness,
    answer_relevancy,
    answer_correctness,
)
from langchain_openrouter import ChatOpenRouter
from light_embed import TextEmbedding
from langchain_core.embeddings import Embeddings
from ragas.llms import LangchainLLMWrapper
from ragas.embeddings import LangchainEmbeddingsWrapper
import pandas as pd

# ==========================================
# 0. PROJECT PATH SETUP
# ==========================================

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from backend.llm import answer_the_given_question

# ==========================================
# 1. CONFIGURATION
# ==========================================

load_dotenv()

model = ChatOpenRouter(
    model="nvidia/nemotron-3-ultra-550b-a55b:free",
    temperature=0.1,
)
llm = LangchainLLMWrapper(model)

TEST_FILE = Path(__file__).parent / "generator_golden_data.json"
OUTPUT_FILE = "generator_evaluation_results.csv"


# ==========================================
# 2. CUSTOM EMBEDDINGS
# ==========================================

class RagasEmbeddings(Embeddings):
    def __init__(self):
        self.model_name = "onnx-models/all-MiniLM-L6-v2-onnx"
        self.encoder = TextEmbedding(model_name_or_path=self.model_name)
        self.model = self.model_name

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors = self.encoder.encode(texts)
        return [v.tolist() if hasattr(v, "tolist") else list(v) for v in vectors]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


embedding_object = RagasEmbeddings()
embeddings = LangchainEmbeddingsWrapper(embedding_object)

# ==========================================
# 3. LOAD TEST CASES
# ==========================================

with open(TEST_FILE, "r", encoding="utf-8") as f:
    test_cases = json.load(f)

print(f"Loaded {len(test_cases)} test cases\n")

# ==========================================
# 4. RUN ALL TEST CASES & STORE RESPONSES
# ==========================================

rows = []

for i, case in enumerate(test_cases, start=1):
    question = case["question"]
    ground_truth = case.get("ground_truth", "")
    contexts = case.get("golden_contexts", [])

    print(f"[{i}/{len(test_cases)}] {question[:80]}...")

    try:
        context_str = "\n\n".join(contexts)

        answer = answer_the_given_question(
            question=question,
            context=context_str,
            session_id="test_session"
        )

        row = {
            "user_input": question,
            "response": answer,
            "retrieved_contexts": contexts,      # list
            "reference": ground_truth
        }
        rows.append(row)
        print("  → Success\n")

    except Exception as e:
        print(f"  → Failed: {e}\n")
        row = {
            "user_input": question,
            "response": "",
            "retrieved_contexts": contexts,
            "reference": ground_truth
        }
        rows.append(row)

# ==========================================
# 5. SAVE RESPONSES BEFORE EVALUATION
# ==========================================

Path("results").mkdir(exist_ok=True)



print(f"Saved all responses to → {responses_path}")
# ==========================================
# 6. FILTER VALID ROWS
# ==========================================

valid_rows = [
    row for row in rows
    if row["response"] and row["retrieved_contexts"]
]

print(f"Total cases     : {len(rows)}")
print(f"Valid cases     : {len(valid_rows)}")
print(f"Failed cases    : {len(rows) - len(valid_rows)}\n")

if not valid_rows:
    raise RuntimeError("No valid rows to evaluate.")

# ==========================================
# 7. RUN RAGAS EVALUATION
# ==========================================

dataset = Dataset.from_list(valid_rows)

metrics = [faithfulness, answer_relevancy, answer_correctness]

for metric in metrics:
    metric.llm = llm
    metric.embeddings = embeddings

print("Running RAGAS evaluation...")
results = evaluate(
    dataset=dataset,
    metrics=metrics,
    batch_size=9,
)

# ==========================================
# 8. SAVE RAGAS RESULTS
# ==========================================

results_df = results.to_pandas().round(3)

output_path = Path("results") / OUTPUT_FILE
results_df.to_csv(output_path, index=False)

print("\n========== RAGAS RESULTS ==========")
print(results_df)

print("\n========== AVERAGE SCORES ==========")
print(results_df.mean(numeric_only=True).round(3))

print(f"\nRAGAS results saved to → {output_path}")