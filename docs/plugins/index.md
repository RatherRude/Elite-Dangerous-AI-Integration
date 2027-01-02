# Plugins

COVAS:NEXT offers an extensive plugin API, which allows 3rd parties to extend the functionality of your assistant, integrating it with various other tools, or just adding additional features.

# First Official Plugins

| Plugin | Description | Releases |
|--------|-------------|----------|
| **Cohere Transcribe 2 Nano** (Recommended) | Free, ultra-fast local STT plugin (multilingual). Slightly larger than Parakeet, but faster and more accurate. | [Releases](https://github.com/COVAS-Labs/plugin-cohere-transcribe-stt/releases) |
| **Parakeet** | Free, local STT Plugin (Multilingual) | [Releases](https://github.com/COVAS-Labs/plugin-parakeet-stt/releases) |
| **TinyASR** | Lightweight, offline STT with support for 18 languages. Uses less memory and runs faster than Cohere Transcribe 2 Nano, but is less accurate. | [Releases](https://github.com/COVAS-Labs/plugin-tinyasr-stt/releases) |
| **Supertonic** | Free, local TTS Plugin (Multilingual) | [Releases](https://github.com/COVAS-Labs/plugin-supertonic-tts/releases) |
| **Pocket-TTS** | Fast, low-resource local TTS with basic voice cloning. Supports English plus [downloadable models](https://github.com/COVAS-Labs/plugin-pocket-tts#additional-languages) for French, German, Italian, Portuguese, and Spanish. | [Releases](https://github.com/COVAS-Labs/plugin-pocket-tts/releases) |
| **Kokoro** | Resource-intensive TTS Plugin with very high-quality output | [Releases](https://github.com/COVAS-Labs/plugin-kokoro-tts/releases) |
| **Phonon TTS** (Recommended) | Ultra-fast TTS Plugin with voice cloning | [Releases](https://github.com/COVAS-Labs/plugin-phonon-tts/releases) |
| **Gemma** (Recommended) | Free, local Embedding Plugin (Multilingual) | [Releases](https://github.com/COVAS-Labs/plugin-gemma-embedding/releases) |
| **Elevenlabs** | Paid, Cloud STT&TTS Plugin (Multilingual) | [Releases](https://github.com/COVAS-Labs/plugin-elevenlabs/releases) |
| **Microsoft Azure Speech** | Cloud speech-to-text and text-to-speech. Use either or both with your Azure Speech key and region. | [Releases](https://github.com/COVAS-Labs/plugin-azure-speech/releases) |

# Built-in Providers (Beta)

These providers are included in the latest COVAS:NEXT beta and do not require a separate plugin download. Select them in **Advanced Settings**.

* **COVASLabs** connects to our community server for speech-to-text, text-to-speech, and embeddings. You can use it for any combination of these and keep your current providers for the rest.
* **Plugin Host** connects to your own [COVAS Plugin Host](https://github.com/COVAS-Labs/covas-plugin-host#run) on the same PC or another machine on your local network. Set up the standalone host separately to use its speech-to-text, text-to-speech, and embedding models.

# Plugin installation
Downloaded plugins are installed in the `plugins` folder, found here:

* Windows: `%appdata%\com.covas-next.ui\plugins`
* Linux: `~/.var/app/com.covasnext.ui/data/com.covas-next.ui/plugins`

To install a plugin, download the packaged plugin archive and extract it to a subfolder inside the `plugins` directory.  
Ensure that the manifest is found at `C:/Users/USERNAME/AppData/Roaming/com.covas-next.ui/plugins/SUB-FOLDER/manifest.json`, otherwise the plugin will not load.

# For developers

- [Plugin development](Development.md): loading, lifecycle, settings, actions,
  events, and model providers.
- [Plugin UI and Runtime Integration](ui-integration.md): declarative views,
  plugin-owned translations, structured interactions, navigation, and live updates.
