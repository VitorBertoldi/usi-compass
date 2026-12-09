"""Helpers shared by the Spark analyses (S1-S5)."""

from hashlib import sha256
from pathlib import Path

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import NullType

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LOAD_DIR = PROJECT_ROOT / "data" / "load"
PARQUET_DIR = PROJECT_ROOT / "data" / "parquet"

# Written next to each snapshot. Spark skips files starting with "_" when reading Parquet.
FINGERPRINT_FILE = "_source.sha256"


class NotCompared(Exception):
    """The database to compare with is not available; the message says why."""


def start_spark(app_name: str) -> SparkSession:
    spark = (
        SparkSession.builder.master("local[2]")
        .appName(app_name)
        # Local run: bind to localhost so Spark starts on any network setup.
        .config("spark.driver.bindAddress", "127.0.0.1")
        .config("spark.driver.host", "127.0.0.1")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("ERROR")
    return spark


def parquet_snapshot(spark: SparkSession, load_file: str, refresh: bool = False) -> DataFrame:
    """Read a load file, e.g. "mongodb/articles", through its Parquet snapshot.

    The snapshot holds the whole file (all columns) in data/parquet/<load_file>/, so
    every analysis reading the same file shares it and selects the columns it needs.
    It is rebuilt only when the source file changed (or with refresh=True); otherwise
    the existing files are reused and rerunning an analysis leaves them untouched.
    """
    source = LOAD_DIR / f"{load_file}.jsonl"
    snapshot = PARQUET_DIR / load_file
    fingerprint_file = snapshot / FINGERPRINT_FILE
    fingerprint = sha256(source.read_bytes()).hexdigest()

    is_current = (
        fingerprint_file.is_file() and fingerprint_file.read_text().strip() == fingerprint
    )
    if refresh or not is_current:
        table = spark.read.json(str(source))
        # Parquet cannot store a column whose type is unknown because it is always null.
        table = table.select(
            *[
                F.col(field.name).cast("string") if isinstance(field.dataType, NullType)
                else F.col(field.name)
                for field in table.schema.fields
            ]
        )
        table.write.mode("overwrite").parquet(str(snapshot))
        fingerprint_file.write_text(fingerprint + "\n")
    return spark.read.parquet(str(snapshot))
