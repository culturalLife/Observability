"""
app/integrations/spark/session.py
-----------------------------------
PySpark SparkSession singleton.

Thread-safe singleton — created once at startup, shared across all requests.
Import SparkInitError from here for consistent error handling.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
from typing import Optional

from pyspark.sql import SparkSession

from app.core.exceptions import SparkInitError

log = logging.getLogger("mistral_obs.spark.session")

# ── Python / JVM environment setup ───────────────────────────────────────────

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
os.environ.setdefault("PYSPARK_DRIVER_PYTHON", sys.executable)

# Pin JDK 21 if installed (Windows)
_JDK21 = r"C:\Program Files\Microsoft\jdk-21.0.12.8-hotspot"
if os.path.exists(_JDK21):
    os.environ["JAVA_HOME"] = _JDK21
    os.environ["PATH"] = os.path.join(_JDK21, "bin") + os.pathsep + os.environ.get("PATH", "")

_JAVA_OPTS = (
    "--add-opens=java.base/java.lang=ALL-UNNAMED "
    "--add-opens=java.base/java.lang.invoke=ALL-UNNAMED "
    "--add-opens=java.base/java.lang.reflect=ALL-UNNAMED "
    "--add-opens=java.base/java.io=ALL-UNNAMED "
    "--add-opens=java.base/java.net=ALL-UNNAMED "
    "--add-opens=java.base/java.nio=ALL-UNNAMED "
    "--add-opens=java.base/java.util=ALL-UNNAMED "
    "--add-opens=java.base/java.util.concurrent=ALL-UNNAMED "
    "--add-opens=java.base/java.util.concurrent.atomic=ALL-UNNAMED "
    "--add-opens=java.base/sun.nio.ch=ALL-UNNAMED "
    "--add-opens=java.base/sun.nio.cs=ALL-UNNAMED "
    "--add-opens=java.base/sun.security.action=ALL-UNNAMED "
    "--add-opens=java.base/jdk.internal.reflect=ALL-UNNAMED "
    "--add-opens=java.base/jdk.internal.ref=ALL-UNNAMED"
)
os.environ.setdefault("JDK_JAVA_OPTIONS", _JAVA_OPTS)

# ── Singleton ─────────────────────────────────────────────────────────────────

_lock = threading.Lock()
_spark_instance: Optional[SparkSession] = None


def get_spark(app_name: str = "MistralObservabilityBackend") -> SparkSession:
    """
    Returns the shared SparkSession, creating it on the first call.
    Raises SparkInitError if session creation fails.
    """
    global _spark_instance

    if _spark_instance is not None:
        return _spark_instance

    with _lock:
        if _spark_instance is not None:
            return _spark_instance

        try:
            log.info("Initialising SparkSession …")
            spark = (
                SparkSession.builder
                .appName(app_name)
                .master("local[*]")
                .config("spark.driver.extraJavaOptions", _JAVA_OPTS)
                .config("spark.executor.extraJavaOptions", _JAVA_OPTS)
                .config("spark.driver.memory", "2g")
                .config("spark.sql.shuffle.partitions", "4")
                .config("spark.ui.enabled", "false")
                .getOrCreate()
            )
            spark.sparkContext.setLogLevel("ERROR")
            _spark_instance = spark
            log.info("SparkSession ready (app=%s).", app_name)
            return _spark_instance
        except Exception as exc:
            raise SparkInitError(
                f"Failed to create SparkSession: {exc}",
                origin="app.integrations.spark.session.get_spark",
            ) from exc


def stop_spark() -> None:
    """Gracefully stop the SparkSession. Safe to call if never started."""
    global _spark_instance
    if _spark_instance is not None:
        try:
            _spark_instance.stop()
        except Exception as exc:
            log.warning("Error stopping SparkSession: %s", exc)
        finally:
            _spark_instance = None
