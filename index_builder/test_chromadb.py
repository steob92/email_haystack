import chromadb
from chromadb.config import Settings


def main() -> None:
    client = chromadb.EphemeralClient(settings=Settings(anonymized_telemetry=False))
    collection = client.create_collection(name="synthetic-mail", embedding_function=None)
    collection.add(
        ids=["sample-1"],
        documents=["Synthetic meeting reminder"],
        embeddings=[[1.0, 0.0]],
    )
    matches = collection.query(query_embeddings=[[1.0, 0.0]], n_results=1)
    if matches["ids"] != [["sample-1"]]:
        raise RuntimeError("Chroma did not return the synthetic record.")
    print("Chroma returned the synthetic record.")


if __name__ == "__main__":
    main()
