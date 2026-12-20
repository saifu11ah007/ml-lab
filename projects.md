# Projects

Built from top to bottom. Add, remove or reorder them at any time.
Each project is a `##` heading with a short description under it.
Renaming a heading starts that project again from scratch.

## Mini RAG Search Engine
A retrieval engine for question answering, built from scratch. Text chunking, BM25 keyword search,
dense vector search using latent semantic analysis, hybrid rank fusion, reranking, and an evaluation
module that reports recall@k, MRR and nDCG on a small built-in corpus.

## Tiny GPT From Scratch
A small GPT language model in PyTorch. Byte-pair tokenizer, causal self-attention, transformer blocks,
a training loop on a tiny built-in text, and text generation with temperature, top-k and top-p sampling.

## Prompt Injection Detector
A classifier that flags prompt injection and jailbreak attempts against LLM apps. Synthetic dataset
generator, text features, rule-based baseline, trained classifier, threshold tuning, and an evaluation
report with precision, recall and the most common mistakes.

## Autograd Engine
A small deep learning framework on NumPy. Tensors with automatic differentiation, layers, losses,
SGD and Adam optimizers, numerical gradient checking, and a neural network trained on a toy dataset.

## Model Drift Monitor
Detects when a deployed ML model's input data or predictions change. PSI, Kolmogorov-Smirnov and
chi-square tests, sliding windows, alert rules, and a simulation of gradual and sudden drift.

## Recommender System Toolkit
Recommendations from user-item interactions. Synthetic interaction data, popularity baseline,
item-based collaborative filtering, matrix factorization with ALS, cold-start handling, and ranking
metrics to compare the methods.

## Time Series Anomaly Detection
Finds unusual behaviour in sensor-style data. Synthetic signals with injected anomalies, seasonal
decomposition, rolling z-score, isolation forest, a small PyTorch autoencoder, and a benchmark.

## Reinforcement Learning Playground
Agents that learn in small grid worlds. Environment, value iteration, Q-learning, SARSA, a small DQN
in PyTorch, and an experiment runner that compares their learning curves.
