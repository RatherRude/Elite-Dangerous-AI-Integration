# Plugins

COVAS:NEXT offers an extensive plugin API, which allows 3rd parties to extend the functionality of your assistant, integrating it with various other tools, or just adding additional features.

# First Official Plugins

| Plugin | Description | Releases |
|--------|-------------|----------|
| **Cohere Transcribe 2 Nano** (Recommended) | Free, ultra-fast local STT plugin (multilingual). Slightly larger than Parakeet, but faster and more accurate. | [Releases](https://github.com/COVAS-Labs/plugin-cohere-transcribe-stt/releases) |
| **Parakeet** | Free, local STT Plugin (Multilingual) | [Releases](https://github.com/COVAS-Labs/plugin-parakeet-stt/releases) |
| **Supertonic** | Free, local TTS Plugin (Multilingual) | [Releases](https://github.com/COVAS-Labs/plugin-supertonic-tts/releases) |
| **Pocket-TTS** | Free, local TTS Plugin with basic voice cloning | [Releases](https://github.com/COVAS-Labs/plugin-pocket-tts/releases) |
| **Kokoro** | Resource-intensive TTS Plugin with very high-quality output | [Releases](https://github.com/COVAS-Labs/plugin-kokoro-tts/releases) |
| **Phonon TTS** (Recommended) | Ultra-fast TTS Plugin with voice cloning | [Releases](https://github.com/COVAS-Labs/plugin-phonon-tts/releases) |
| **Gemma** (Recommended) | Free, local Embedding Plugin (Multilingual) | [Releases](https://github.com/COVAS-Labs/plugin-gemma-embedding/releases) |
| **Elevenlabs** | Paid, Cloud STT&TTS Plugin (Multilingual) | [Releases](https://github.com/COVAS-Labs/plugin-elevenlabs/releases) |

# Plugin installation
All plugins are installed in the `plugins` folder, found here:  

* Windows: `%appdata%\com.covas-next.ui\plugins`
* Linux: `~/.var/app/com.covasnext.ui/data/com.covas-next.ui/plugins`

To install a plugin, download the packaged plugin archive and extract it to a subfolder inside the `plugins` directory.  
Ensure that the manifest is found at `C:/Users/USERNAME/AppData/Roaming/com.covas-next.ui/plugins/SUB-FOLDER/manifest.json`, otherwise the plugin will not load.

# For developers
See the [Development](./Development.md) page.
