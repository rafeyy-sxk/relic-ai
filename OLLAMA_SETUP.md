# 🆓 Ollama Setup Guide (100% FREE)

Ollama runs AI models **locally on your computer** - completely free, no API keys needed!

## Quick Start

### 1. Install Ollama

**Windows:**
- Download from: https://ollama.ai/download
- Run the installer
- Ollama will start automatically

**Mac/Linux:**
```bash
curl -fsSL https://ollama.ai/install.sh | sh
```

### 2. Pull a Model

Open a terminal and run:
```bash
ollama pull llama3.2
```

This downloads the model (about 2GB). Other good options:
- `ollama pull llama3.1` - Larger, more capable
- `ollama pull mistral` - Fast and efficient
- `ollama pull codellama` - Specialized for code
- `ollama pull deepseek-coder` - Great for code refactoring

### 3. Verify It's Working

```bash
ollama run llama3.2 "Hello, world!"
```

If you see a response, it's working! ✅

### 4. Use in Relic

1. Start Streamlit: `streamlit run src/relic/app.py`
2. In the sidebar, select **"Ollama (100% FREE - Local)"**
3. Select your model (e.g., `llama3.2`)
4. Start refactoring! 🚀

## Troubleshooting

**"Cannot connect to Ollama"**
- Make sure Ollama is running: `ollama serve`
- Check the URL is correct (default: `http://localhost:11434`)

**"Model not found"**
- Pull the model: `ollama pull llama3.2`
- Wait for download to complete

**Slow responses**
- Local inference can be slow (especially on CPU)
- Try a smaller model like `llama3.2` instead of `llama3.1`
- Use GPU if available (Ollama auto-detects)

## Why Ollama?

✅ **100% FREE** - No API costs, no limits  
✅ **Private** - Everything runs on your machine  
✅ **No Internet Required** - Works offline  
✅ **No Rate Limits** - Use as much as you want  
✅ **Multiple Models** - Switch between models easily  

Perfect for testing and development!
