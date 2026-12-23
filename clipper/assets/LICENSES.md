# Bundled components

- **Fonts** (`fonts/`): Anton, Archivo Black, Baloo 2, Bangers, Barlow Condensed, Bebas Neue, Bricolage Grotesque, Caveat, Inter, Montserrat, Oswald, Playfair Display, Poppins, Rubik, Space Grotesk, Unbounded. The interface uses Archivo. All under the SIL Open Font License 1.1, full text: https://openfontlicense.org. The authors are listed in each file.
- **Emoji** (`emoji/`): Fluent Emoji 3D by Microsoft, MIT license, resized to 256 pixels. https://github.com/microsoft/fluentui-emoji
- **face_yunet.onnx**: YuNet, from OpenCV Zoo, MIT license. https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet
- **yamnet_class_map.csv** and the YAMNet model downloaded on first use: Google, Apache 2.0 license. https://github.com/tensorflow/models/tree/master/research/audioset/yamnet

Downloaded on first use, each checked against a fixed SHA-256 and used only on your computer:

- **Whisper** transcription models, OpenAI, MIT license, converted for faster-whisper.
- **paraphrase-multilingual-MiniLM-L12-v2**, Sentence Transformers, Apache 2.0 license: compares meanings, for choosing clips and emoji. https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
- **CAM++**, WeSpeaker, Apache 2.0 license: tells voices apart. https://github.com/wenet-e2e/wespeaker
- **DeepFilterNet3**, Hendrik Schröter, MIT license: the studio voice. https://github.com/Rikorose/DeepFilterNet
- **M2M100** 1.2B (or 418M with little memory), Meta AI, MIT license, converted for CTranslate2: translates subtitles, only if a language is chosen. https://huggingface.co/facebook/m2m100_1.2B
