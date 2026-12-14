#!/usr/bin/env python3
"""Train the tree-smuggling image classifier and export a TFLite model.

Dataset layout (one folder per class):
    data/dataset/normal/*.jpg
    data/dataset/person/*.jpg
    data/dataset/logging/*.jpg

Run:
    python training/train_classifier.py --data data/dataset --out models

Colour images are resized to 128x128. The model is MobileNetV3Small with an
ImageNet backbone, a small classification head, and preprocessing baked in, so
the Pi can feed raw 0-255 RGB frames straight to the TFLite interpreter.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import tensorflow as tf
from sklearn.metrics import classification_report, confusion_matrix
from tensorflow import keras
from tensorflow.keras import layers

AUTOTUNE = tf.data.AUTOTUNE


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="data/dataset", help="class folders")
    parser.add_argument("--out", default="models", help="output folder")
    parser.add_argument("--image-size", type=int, default=128)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--epochs", type=int, default=12)
    parser.add_argument("--finetune-epochs", type=int, default=6)
    parser.add_argument("--unfreeze-layers", type=int, default=40)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--int8", action="store_true", help="full int8 quantization")
    return parser.parse_args()


def load_datasets(args):
    data_dir = Path(args.data)
    if not data_dir.exists():
        raise SystemExit(f"dataset folder not found: {data_dir}")

    common = dict(
        directory=str(data_dir),
        labels="inferred",
        label_mode="categorical",
        image_size=(args.image_size, args.image_size),
        batch_size=args.batch_size,
        validation_split=0.2,
        seed=args.seed,
    )
    train_ds = keras.utils.image_dataset_from_directory(subset="training", **common)
    val_ds = keras.utils.image_dataset_from_directory(subset="validation", **common)
    class_names = train_ds.class_names
    if len(class_names) < 2:
        raise SystemExit("need at least two class folders")

    augment = keras.Sequential(
        [
            layers.RandomFlip("horizontal"),
            layers.RandomRotation(0.08),
            layers.RandomZoom(0.1),
            layers.RandomContrast(0.15),
        ],
        name="augment",
    )

    def augment_fn(images, labels):
        return augment(images, training=True), labels

    train_ds = (
        train_ds.map(augment_fn, num_parallel_calls=AUTOTUNE)
        .prefetch(AUTOTUNE)
    )
    val_ds = val_ds.prefetch(AUTOTUNE)
    return train_ds, val_ds, class_names


def build_model(num_classes: int, image_size: int):
    inputs = keras.Input(shape=(image_size, image_size, 3), name="image")
    # Bake preprocessing into the graph: input stays 0-255.
    x = layers.Rescaling(1.0 / 127.5, offset=-1.0, name="rescale")(inputs)
    backbone = keras.applications.MobileNetV3Small(
        include_top=False,
        weights="imagenet",
        input_shape=(image_size, image_size, 3),
    )
    backbone.trainable = False
    x = backbone(x, training=False)
    x = layers.GlobalAveragePooling2D(name="gap")(x)
    x = layers.Dropout(0.2, name="dropout")(x)
    outputs = layers.Dense(num_classes, activation="softmax", name="classifier")(x)
    model = keras.Model(inputs, outputs, name="tree_smuggling")
    return model, backbone


def dataset_labels(dataset, class_names):
    y_true = []
    for _images, labels in dataset:
        y_true.extend(np.argmax(labels.numpy(), axis=1))
    return np.array(y_true), class_names


def evaluate(model, val_ds, class_names, out_dir: Path) -> None:
    y_true, _ = dataset_labels(val_ds, class_names)
    probs = model.predict(val_ds, verbose=0)
    y_pred = np.argmax(probs, axis=1)
    report = classification_report(
        y_true, y_pred, target_names=class_names, zero_division=0
    )
    matrix = confusion_matrix(y_true, y_pred).tolist()
    text = f"classes: {class_names}\n\n{report}\nconfusion matrix:\n{matrix}\n"
    print(text)
    (out_dir / "report.txt").write_text(text)


def representative_dataset(data_dir: Path, image_size: int, limit: int = 200):
    files = sorted(
        p
        for p in data_dir.rglob("*")
        if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".bmp"}
    )[:limit]
    for path in files:
        image = keras.utils.load_img(path, target_size=(image_size, image_size))
        array = keras.utils.img_to_array(image)
        yield [array[None, ...].astype(np.float32)]


def main() -> int:
    args = parse_args()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    tf.keras.utils.set_random_seed(args.seed)
    train_ds, val_ds, class_names = load_datasets(args)
    print("classes:", class_names)

    model, backbone = build_model(len(class_names), args.image_size)
    model.compile(
        optimizer=keras.optimizers.Adam(1e-3),
        loss="categorical_crossentropy",
        metrics=["accuracy"],
    )

    callbacks = [
        keras.callbacks.EarlyStopping(
            monitor="val_accuracy", patience=5, restore_best_weights=True
        ),
        keras.callbacks.ModelCheckpoint(
            str(out_dir / "tree_smuggling.keras"),
            monitor="val_accuracy",
            save_best_only=True,
        ),
    ]
    model.fit(
        train_ds,
        validation_data=val_ds,
        epochs=args.epochs,
        callbacks=callbacks,
    )

    if args.finetune_epochs > 0:
        print("fine-tuning the top of the backbone")
        backbone.trainable = True
        unfreeze = max(0, len(backbone.layers) - args.unfreeze_layers)
        for layer in backbone.layers[:unfreeze]:
            layer.trainable = False
        model.compile(
            optimizer=keras.optimizers.Adam(1e-5),
            loss="categorical_crossentropy",
            metrics=["accuracy"],
        )
        model.fit(
            train_ds,
            validation_data=val_ds,
            epochs=args.finetune_epochs,
            callbacks=callbacks,
        )

    evaluate(model, val_ds, class_names, out_dir)
    (out_dir / "labels.txt").write_text("\n".join(class_names) + "\n")

    converter = tf.lite.TFLiteConverter.from_keras_model(model)
    converter.optimizations = [tf.lite.Optimize.DEFAULT]
    if args.int8:
        converter.representative_dataset = lambda: representative_dataset(
            Path(args.data), args.image_size
        )
        converter.target_spec.supported_ops = [tf.lite.OpsSet.TFLITE_BUILTINS_INT8]
        converter.inference_input_type = tf.int8
        converter.inference_output_type = tf.int8
    tflite_model = converter.convert()
    tflite_path = out_dir / "tree_smuggling.tflite"
    tflite_path.write_bytes(tflite_model)
    print(f"wrote {tflite_path} ({len(tflite_model) / 1024:.1f} KiB)")
    print(f"wrote {out_dir / 'labels.txt'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
