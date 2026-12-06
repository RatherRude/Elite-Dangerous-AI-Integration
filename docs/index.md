# Getting Started

Welcome to the setup guide for COVAS:NEXT! Follow the steps below to get up and running. If you encounter any issues along the way, check the **Common Issues** section under each step and join the [Discord server](https://discord.gg/9c58jxVuAT) for additional support.

## Important Notes Before You Begin

- **Microphone:** You will need a working microphone to interact with the AI and preferably a headset to prevent the AI from hearing itself.

For device selection, Linux audio-server setup, and platform caveats, see [Audio devices](advanced/audio.md).

- **Antivirus Software:** Some antivirus software may flag the application as a virus due to **a false positive**. This can be very annoying and you may need to add an exception in your antivirus software or disable it, if you encounter this issue.

Also, please check our [FAQ](./10_faq.md) for additional information.

---

## Step 1: Download the Application

[:fontawesome-solid-download: Download from GitHub](https://github.com/RatherRude/Elite-Dangerous-AI-Integration/releases/latest){ .md-button .md-button--primary }

1. Download the MSI installer.

??? note "Common Issues"

    - **Problem:** A virus was detected during the download.

        **Solution:** Some antivirus software may flag the application as a virus due to a false positive. The application is safe to use.
        If the issue persists, you may need to add an exception in your antivirus software or disable it temporarily while downloading.

---

## Step 2: Install COVAS:NEXT

1. Double-click on the downloaded msi file to start the installer. 

---

## Step 3: Start the Application

1. You will find COVAS:NEXT in your windows start menu from where you can start it or create additional shortcuts.

??? note "Common Issues"

    - **Problem:** A virus was detected.
    
        **Solution:** Add an exception for the application in your antivirus software or disable it temporarily.

    - **Problem:** The window closes immediately.
    
        **Solution:** Contact support. This may be an application issue requiring developer intervention.

    - **Problem:** An error message appears on startup.
    
        **Solution:** Contact support with details from the error message.

---

## Step 4: Obtain an API Key

## Step 4 - Option 1: Using OpenAI API Key (recommended)

1. Navigate to [platform.openai.com](https://platform.openai.com/) and sign up for an account.

2. Create an API key at [platform.openai.com/api-keys](https://platform.openai.com/api-keys). 

3. You may need to charge your account with some money before you can use the API key.

??? note "Common Issues"

    - **Problem:** I don't want to pay for an API key.
    
        **Solution:** You can use Google AI Studio as an alternative, which provides a free tier. However, it has limitations and may not perform as well as OpenAI.
    
    - **Problem:** I already have a ChatGPT subscription.

        **Solution:** ChatGPT and the OpenAI API are separate services. You cannot use a ChatGPT Subscription for COVAS:NEXT. You will need to sign up for an OpenAI account and generate an API key via [platform.openai.com](https://platform.openai.com/).

---

## Step 4 - Option 2: Using Gemini API Key (free, but not as reliable)

1. Navigate to [Google AI Studio](https://aistudio.google.com/) and log in with your Google account.

2. Create an API key at [Google AI Studio API Keys](https://aistudio.google.com/apikey) using the "Create API Key" button.

3. Follow the instructions to setup a project and receive your API key.

## Step 5: Configure Your Profile

1. In the configuration UI, enter your commander name.

2. Next, enter your API key. It should automatically detect the provider based on the key you entered.

3. We recommend using Push-to-Talk (PTT) for voice detection and setting the keybind accordingly (HOTAS, Controller or Keyboard supported).

??? note "Common Issues"

    - **Problem:** I don’t know what to enter as the commander name.
    
        **Solution:** Use any name you prefer. This is how the AI will address you in the game and relate events inside the game to you.

    - **Problem:** I don’t know how to obtain an API key.
    
        **Solution:** Visit [OpenAI API Keys](https://platform.openai.com/api-keys) to sign up and generate a key if you haven’t done so already. Note that you may need to add credits to your account to activate the API.

---

## Step 5: Start the AI Assistant

1. Click the "Start AI Assistant" button to get started.

2. Verify that the chat log window appears.

3. Look for any error messages in the log window immediately after starting the application.

??? note "Common Issues"

    - **Problem:** The application is unresponsive or stuck loading.
    
        **Solution:** Close the application and try again. If the issue persists, reach out to support for assistance.

---

## Step 6: Test the Application’s Voice Detection

1. Start speaking into your microphone, either using Push-to-Talk (PTT) or voice detection.

2. Verify that your speech text appears in the log window.

??? note "Common Issues"

    - **Problem:** An error message appears containing the number "429"
        
        **Solution:** If you have recently charged your credit balance, you may need to wait a few minute for the payment to process. If you have not charged your account, you need to do so to use the API.

    - **Problem:** Nothing happens when you speak.
    
        **Solution:** Check your microphone settings and ensure it’s properly configured for the application.

### Local transcription with GigaAM v4

Select **GigaAM v4** under **Settings → Advanced → STT / Microphone Settings**. The first utterance downloads about 247 MB of model files. After that, your recordings are transcribed in Russian or English on your CPU without a network request. In Voice Detection mode, the app sends each utterance to the recognizer once it detects a pause.

Choose [Supertonic 3](#local-voice-with-supertonic-3) for local speech playback as well.

**GigaAM v4 Streaming (Experimental)** starts recognition as you speak in Voice Detection mode. COVAS:NEXT sends the final command after the usual pause. This provider downloads about 252 MB of separate [streaming RNN-T weights](https://huggingface.co/ai-babai/gigaam-v4-onnx/tree/b383b237364db47ff2e0682cde51be5396c97b7b/rnnt-streaming-640ms). Switch back to **GigaAM v4** in the microphone settings to use the original recognizer.

---

## Step 7: Check the Response

1. After you speak, confirm that the AI generates a response, visible in the log window.

2. Ensure that the application reads the response text aloud.

### Local voice with Supertonic 3

Select **Supertonic 3** under **Settings → Advanced → TTS / Speaker Settings**. The first voice response downloads about 400 MB of model files to the application data folder. Later voice responses run on your CPU without an internet connection or an API key for speech synthesis.

The default voice is **Olivia** in **English** with **8 quality steps**. Change the voice, language, or quality in your character’s voice settings. Set the character’s **Speed** to `1.15` to match the Supertonic demo setting.

The downloaded model is covered by the [Supertonic 3 model license](https://huggingface.co/supertone-oss-archive/supertonic-3/blob/main/LICENSE).

??? note "Common Issues"

    - **Problem:** The application doesn't generate or read out responses.
    
        **Solution:** Ensure your audio output is working correctly. If the issue persists, check for error messages and consult support if needed.

---

## Step 8: Test a Command

1. Try issuing a command to the AI, such as "Retract landing gear."

2. Observe if the AI performs the action.

3. Read more about the available commands in the [Actions](./20_actions.md) documentation.

??? note "Common Issues"

    - **Problem:** The AI acknowledges the command but does not perform it.**
    
        **Solution:** Check if the orange "action" line appears in the log window. If it does, but nothing happens, check your keybindings as described in the [Actions](./20_actions.md) documentation. If the orange line does not appear, the AI chose to pretend, which is a common issue for free, small or generally bad models. When using a paid OpenAI subscription, contact us to troubleshoot the issue.

    - **Problem:** The AI tells me to check the keybindings.
    
        **Solution:** Check the [Actions](./20_actions.md) documentation for more information.

---
