FROM apache/airflow:2.10.4-python3.11

USER airflow

COPY --chown=airflow:root services/airflow /app/services/airflow
RUN pip install --no-cache-dir /app/services/airflow

COPY --chown=airflow:root services/airflow/dags /opt/airflow/dags
COPY --chown=airflow:root services/airflow/entrypoint.sh /opt/airflow/entrypoint.sh
RUN chmod +x /opt/airflow/entrypoint.sh

EXPOSE 8080

ENTRYPOINT ["/opt/airflow/entrypoint.sh"]
