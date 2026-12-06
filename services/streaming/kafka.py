import json
import threading
import time
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait

from confluent_kafka import Consumer, KafkaError, KafkaException, Producer
from confluent_kafka.admin import AdminClient, NewTopic


def ensure_topics(bootstrap, topics, partitions):
    admin = AdminClient({"bootstrap.servers": bootstrap})
    definitions = [NewTopic(name, partitions, 1) for name in dict.fromkeys(topics.values())]
    for future in admin.create_topics(definitions, operation_timeout=10, request_timeout=15).values():
        try:
            future.result()
        except KafkaException as error:
            if error.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
                raise


def make_producer(bootstrap):
    return Producer({
        "bootstrap.servers": bootstrap,
        "enable.idempotence": True,
        "message.timeout.ms": 15000,
    })


def publish(producer, topic, messages):
    errors = []

    def on_delivery(error, record):
        if error is not None:
            errors.append(error)

    for message in messages:
        key = message["conversation_id"].encode("utf-8")
        value = json.dumps(message, ensure_ascii=False, allow_nan=False).encode("utf-8")
        while True:
            try:
                producer.produce(topic, key=key, value=value, on_delivery=on_delivery)
                break
            except BufferError:
                producer.poll(1)
                if errors:
                    raise KafkaException(errors[0])
        producer.poll(0)
    if producer.flush(20):
        raise TimeoutError(f"Timed out waiting for delivery to {topic}")
    if errors:
        raise KafkaException(errors[0])


def decode_record(record):
    message = json.loads(record.value())
    if not isinstance(message, dict):
        raise ValueError("Expected a message object")
    for field in ("message_id", "conversation_id", "text"):
        if not isinstance(message.get(field), str) or not message[field].strip():
            raise ValueError(f"Invalid {field}")
    if not isinstance(message.get("metadata", {}), dict):
        raise ValueError("Invalid metadata")
    message.setdefault("metadata", {})
    return message


def process_record(record, store, run_id, topics, producer, process):
    try:
        message = decode_record(record)
    except (ValueError, TypeError) as error:
        record_id = f"kafka:{record.topic()}:{record.partition()}:{record.offset()}"
        route, payload = store.save(run_id, "dlq", {
            "message_id": record_id,
            "conversation_id": record_id,
            "status": "failed",
            "error_type": type(error).__name__,
            "retry_count": 0,
        })
    else:
        def on_retry(event):
            publish(producer, topics["retry"], [{**event, "run_id": run_id}])

        route, payload = process(message, on_retry)
    publish(producer, topics[route], [{**payload, "run_id": run_id}])


def run_workers(bootstrap, topics, workers, run_id, idle_seconds, store, process):
    stop = threading.Event()

    def consume():
        consumer = Consumer({
            "bootstrap.servers": bootstrap,
            "group.id": f"synapse.{run_id}",
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,
            "enable.auto.offset.store": False,
        })
        producer = make_producer(bootstrap)
        consumer.subscribe([topics["raw"]])
        last_message = time.monotonic()
        try:
            while not stop.is_set():
                record = consumer.poll(1)
                if record is None:
                    if idle_seconds and time.monotonic() - last_message >= idle_seconds:
                        break
                    continue
                if record.error():
                    raise KafkaException(record.error())
                process_record(record, store, run_id, topics, producer, process)
                for offset in consumer.commit(message=record, asynchronous=False):
                    if offset.error:
                        raise KafkaException(offset.error)
                last_message = time.monotonic()
        finally:
            consumer.close()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(consume) for _ in range(workers)]
        try:
            completed, _ = wait(futures, return_when=FIRST_EXCEPTION)
            for future in completed:
                future.result()
        except KeyboardInterrupt:
            print("Stopping workers after in-flight messages finish.", flush=True)
        finally:
            stop.set()
