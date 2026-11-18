
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

sys.path.insert(0, str(PROJECT_ROOT))
import json
import textwrap
from datetime import datetime
from langchain_groq import ChatGroq
import pandas as pd

from datasets import Dataset
from dotenv import load_dotenv

from ragas import evaluate
from ragas.metrics import (
    LLMContextPrecisionWithReference,
    LLMContextRecall,
)
from ragas.llms import LangchainLLMWrapper

from langchain_openai import ChatOpenAI

from backend.vector_database import retrieve_chunks


# ============================================================
# 1. CONFIGURATION
# ============================================================

load_dotenv()


CURRENT_DIR = Path(__file__).resolve().parent
DATASET_FILE = CURRENT_DIR / "retrieval_evaluation_golden_data.json"
OUTPUT_FILE = "retriever_evaluation_results.csv"

TOP_K = 10

PRECISION_THRESHOLD = 0.70
RECALL_THRESHOLD = 0.70


# ============================================================
# 2. INITIALIZE EVALUATION LLM
# ============================================================

api_key = os.getenv("OPENROUTER_API_KEY")

if not api_key:
    raise ValueError("OPENROUTER_API_KEY is missing from .env")

evaluator_llm = ChatOpenRouter(
    model="nvidia/nemotron-3-ultra-550b-a55b:free",
    temperature=0.8,
)
ragas_llm = LangchainLLMWrapper(evaluator_llm)


# ============================================================
# 3. LOAD GOLDEN DATASET
# ============================================================

with open(DATASET_FILE, "r", encoding="utf-8") as file:
    golden_data = json.load(file)

if not isinstance(golden_data, list) or not golden_data:
    raise ValueError("retrieval_evaluation_golden_data.json must contain a non-empty JSON array.")

evaluation_data = []
test_cases = []

print("\n" + "=" * 75)
print("WEBBY CHAT - RETRIEVER EVALUATION")
print("=" * 75)

print(f"Dataset       : {DATASET_FILE}")
print(f"Total cases   : {len(golden_data)}")
print(f"Top K         : {TOP_K}")
print(f"Started       : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")


# ============================================================
# 4. RETRIEVE CONTEXTS
# ============================================================

print("\n" + "-" * 75)
print("RETRIEVAL")
print("-" * 75)

for index, item in enumerate(golden_data, start=1):

    # Supports both user_input and question as JSON keys.
    question = item.get("user_input") or item.get("question")
    reference = item.get("reference")
    url = item.get("url")

    if not question or not reference or not url:
        raise ValueError(
            f"Invalid dataset record at index {index}. "
            "Each record needs user_input/question, reference, and url."
        )

    print(f"\n[{index}/{len(golden_data)}] Retrieving contexts...")
    print(f"Question: {question}")

    retrieval_error = None

    try:
        retrieved_chunks = retrieve_chunks(
            question=question,
            top_k=TOP_K,
            url=url
        )

        contexts = [
            chunk["text"]
            for chunk in retrieved_chunks
            if chunk.get("text")
        ]

    except Exception as error:
        print(f"Retrieval error: {error}")
        contexts = []
        retrieval_error = str(error)

    print(f"Retrieved contexts: {len(contexts)}")

    evaluation_data.append({
        "user_input": question,
        "retrieved_contexts": contexts,
        "reference": reference
    })

    test_cases.append({
        "question": question,
        "reference": reference,
        "url": url,
        "retrieved_contexts": contexts,
        "retrieval_error": retrieval_error
    })


# ============================================================
# 5. CREATE RAGAS DATASET
# ============================================================

dataset = Dataset.from_list(evaluation_data)


# ============================================================
# 6. RUN RAGAS EVALUATION
# ============================================================

print("\n" + "=" * 75)
print("RUNNING RAGAS EVALUATION")
print("=" * 75)

metrics = [
    LLMContextPrecisionWithReference(),
    LLMContextRecall()
]

results = evaluate(
    dataset=dataset,
    metrics=metrics,
    llm=ragas_llm,
    raise_exceptions=False
)

results_df = results.to_pandas()


# ============================================================
# 7. PREPARE EVALUATION RESULTS
# ============================================================

report_df = pd.DataFrame(test_cases)

for metric in ["context_precision", "context_recall"]:

    if metric in results_df.columns:
        report_df[metric] = pd.to_numeric(
            results_df[metric],
            errors="coerce"
        )
    else:
        report_df[metric] = float("nan")


def get_status(row):

    if row["retrieval_error"]:
        return "ERROR"

    precision = row["context_precision"]
    recall = row["context_recall"]

    if pd.isna(precision) or pd.isna(recall):
        return "ERROR"

    if (
        precision >= PRECISION_THRESHOLD
        and recall >= RECALL_THRESHOLD
    ):
        return "PASS"

    return "FAIL"


report_df["status"] = report_df.apply(get_status, axis=1)


# ============================================================
# 8. PRINT DEEPEVAL-STYLE TERMINAL REPORT
# ============================================================

print("\n\n" + "=" * 75)
print("EVALUATION RESULTS")
print("=" * 75)

for index, row in report_df.iterrows():

    print(f"\nTest Case #{index + 1}")
    print("-" * 75)

    print(
        "Question:",
        textwrap.shorten(
            str(row["question"]),
            width=110,
            placeholder="..."
        )
    )

    print(f"Retrieved Contexts : {row['retrieved_count'] if 'retrieved_count' in row else len(row['retrieved_contexts'])}")

    precision = row["context_precision"]
    recall = row["context_recall"]

    if pd.notna(precision):
        precision_text = f"{precision:.4f}"
    else:
        precision_text = "N/A"

    if pd.notna(recall):
        recall_text = f"{recall:.4f}"
    else:
        recall_text = "N/A"

    print(
        f"Context Precision : {precision_text} "
        f"(threshold: {PRECISION_THRESHOLD})"
    )

    print(
        f"Context Recall    : {recall_text} "
        f"(threshold: {RECALL_THRESHOLD})"
    )

    print(f"Result            : {row['status']}")

    if row["retrieval_error"]:
        print(f"Error             : {row['retrieval_error']}")


# ============================================================
# 9. CALCULATE OVERALL METRICS
# ============================================================

average_precision = report_df["context_precision"].mean()
average_recall = report_df["context_recall"].mean()

evaluated_cases = report_df[
    ["context_precision", "context_recall"]
].notna().all(axis=1).sum()

passed = (report_df["status"] == "PASS").sum()
failed = (report_df["status"] == "FAIL").sum()
errors = (report_df["status"] == "ERROR").sum()

pass_rate = (
    (passed / evaluated_cases) * 100
    if evaluated_cases else 0
)

overall_score = (
    (average_precision + average_recall) / 2
    if pd.notna(average_precision) and pd.notna(average_recall)
    else float("nan")
)


# ============================================================
# 10. FINAL TERMINAL SUMMARY
# ============================================================

def display_score(score):
    return f"{score:.4f}" if pd.notna(score) else "N/A"


print("\n\n" + "=" * 75)
print("FINAL EVALUATION SUMMARY")
print("=" * 75)

print(f"\nTotal Test Cases       : {len(report_df)}")
print(f"Successfully Evaluated : {evaluated_cases}")
print(f"Passed                 : {passed}")
print(f"Failed                 : {failed}")
print(f"Errors                 : {errors}")

print("\nMETRICS")
print("-" * 75)

print(f"Context Precision      : {display_score(average_precision)}")
print(f"Context Recall         : {display_score(average_recall)}")
print(f"Overall Average        : {display_score(overall_score)}")

print("\nTHRESHOLDS")
print("-" * 75)

print(f"Precision Threshold    : {PRECISION_THRESHOLD}")
print(f"Recall Threshold       : {RECALL_THRESHOLD}")
print(f"Pass Rate              : {pass_rate:.2f}%")

print("\n" + "=" * 75)


# ============================================================
# 11. SAVE RESULTS TO CSV
# ============================================================

# Store retrieved contexts as JSON strings so they remain
# readable and can be reconstructed from the CSV later.

report_df["retrieved_contexts"] = report_df[
    "retrieved_contexts"
].apply(lambda contexts: json.dumps(contexts, ensure_ascii=False))

report_df.to_csv(path_or_buf=f"/results/{OUTPUT_FILE}",
    index=False,
    encoding="utf-8-sig"
)

print(f"\nEvaluation results saved to: /results/{OUTPUT_FILE}")
print("Evaluation completed successfully!")
