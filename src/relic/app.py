"""Streamlit frontend for Relic - Autonomous legacy code refactoring agent."""

import io
import sys
import tempfile
from pathlib import Path
from typing import Optional

# Add project root to path for imports
project_root = Path(__file__).parent.parent.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

import requests
import streamlit as st
from streamlit_lottie import st_lottie

from src.relic.ai_client import AIClient, AIClientError
from src.relic.config import get_settings
from src.relic.gemini_client import GeminiClient, GeminiClientError
from src.relic.ollama_client import OllamaClient
from src.relic.openai_client import OpenAIClient
from src.relic.refactor_engine import RefactorEngine, RefactorEngineError
from src.relic.utils import safe_read_text, safe_write_text

# Page config
st.set_page_config(
    page_title="Relic - AI Code Refactoring",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Custom CSS for glassmorphism and animations
st.markdown(
    """
    <style>
    /* Hide Streamlit branding */
    #MainMenu {visibility: hidden;}
    footer {visibility: hidden;}
    header {visibility: hidden;}
    
    /* Global styles */
    .stApp {
        background: linear-gradient(135deg, #0E1117 0%, #1a1d29 100%);
    }
    
    /* Glassmorphism containers */
    .glass-container {
        background: rgba(38, 39, 48, 0.6);
        backdrop-filter: blur(10px);
        -webkit-backdrop-filter: blur(10px);
        border: 1px solid rgba(0, 255, 148, 0.3);
        border-radius: 16px;
        padding: 24px;
        box-shadow: 0 8px 32px 0 rgba(0, 255, 148, 0.1);
        transition: all 0.3s ease;
    }
    
    .glass-container:hover {
        border-color: rgba(0, 255, 148, 0.6);
        box-shadow: 0 8px 32px 0 rgba(0, 255, 148, 0.2);
    }
    
    /* Code block styling */
    .code-block {
        background: rgba(14, 17, 23, 0.8);
        border: 1px solid rgba(0, 255, 148, 0.2);
        border-radius: 12px;
        padding: 16px;
        font-family: 'Courier New', monospace;
        font-size: 14px;
        line-height: 1.6;
        overflow-x: auto;
        box-shadow: inset 0 2px 4px rgba(0, 0, 0, 0.3);
    }
    
    /* Gradient text */
    .gradient-text {
        background: linear-gradient(135deg, #00FF94 0%, #7B61FF 100%);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        background-clip: text;
        font-size: 3rem;
        font-weight: 800;
        text-align: center;
        margin-bottom: 0.5rem;
        letter-spacing: -0.02em;
    }
    
    .gradient-subtitle {
        background: linear-gradient(135deg, #00FF94 0%, #7B61FF 100%);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        background-clip: text;
        font-size: 1.2rem;
        text-align: center;
        opacity: 0.8;
        margin-bottom: 2rem;
    }
    
    /* Button styling */
    .stButton > button {
        background: linear-gradient(135deg, #00FF94 0%, #7B61FF 100%);
        color: #0E1117;
        border: none;
        border-radius: 12px;
        padding: 0.75rem 2rem;
        font-weight: 600;
        font-size: 1rem;
        transition: all 0.3s ease;
        box-shadow: 0 4px 15px rgba(0, 255, 148, 0.3);
    }
    
    .stButton > button:hover {
        transform: translateY(-2px);
        box-shadow: 0 6px 20px rgba(0, 255, 148, 0.5);
    }
    
    /* Sidebar styling */
    .css-1d391kg {
        background-color: #0E1117;
    }
    
    /* Text input styling */
    .stTextInput > div > div > input {
        background-color: rgba(38, 39, 48, 0.6);
        border: 1px solid rgba(0, 255, 148, 0.3);
        border-radius: 8px;
        color: #FAFAFA;
    }
    
    .stTextInput > div > div > input:focus {
        border-color: #00FF94;
        box-shadow: 0 0 0 2px rgba(0, 255, 148, 0.2);
    }
    
    /* Selectbox styling */
    .stSelectbox > div > div > select {
        background-color: rgba(38, 39, 48, 0.6);
        border: 1px solid rgba(0, 255, 148, 0.3);
        border-radius: 8px;
        color: #FAFAFA;
    }
    
    /* File uploader styling */
    .stFileUploader > div {
        background-color: rgba(38, 39, 48, 0.6);
        border: 2px dashed rgba(0, 255, 148, 0.3);
        border-radius: 12px;
        padding: 2rem;
        transition: all 0.3s ease;
    }
    
    .stFileUploader > div:hover {
        border-color: rgba(0, 255, 148, 0.6);
        background-color: rgba(38, 39, 48, 0.8);
    }
    
    /* Success/Error messages */
    .stSuccess {
        background-color: rgba(0, 255, 148, 0.1);
        border-left: 4px solid #00FF94;
        border-radius: 8px;
        padding: 1rem;
    }
    
    .stError {
        background-color: rgba(255, 0, 0, 0.1);
        border-left: 4px solid #FF0000;
        border-radius: 8px;
        padding: 1rem;
    }
    
    /* Animation container */
    .lottie-container {
        display: flex;
        justify-content: center;
        align-items: center;
        padding: 2rem;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


def load_lottie_url(url: str) -> Optional[dict]:
    """Load Lottie animation from URL."""
    try:
        response = requests.get(url, timeout=10)
        if response.status_code == 200:
            return response.json()
    except Exception:
        pass
    return None


# Initialize session state
if "refactor_engine" not in st.session_state:
    st.session_state.refactor_engine = None
if "original_code" not in st.session_state:
    st.session_state.original_code = None
if "refactored_code" not in st.session_state:
    st.session_state.refactored_code = None
if "is_refactoring" not in st.session_state:
    st.session_state.is_refactoring = False


# Header
st.markdown(
    """
    <div class="gradient-text">⚡ RELIC</div>
    <div class="gradient-subtitle">Autonomous Legacy Code Refactoring Agent</div>
    """,
    unsafe_allow_html=True,
)

# Sidebar
with st.sidebar:
    st.markdown(
        "<h2 style='color: #00FF94; margin-bottom: 2rem;'>⚙️ Configuration</h2>",
        unsafe_allow_html=True,
    )

    provider = st.selectbox(
        "🤖 AI Provider",
        ["Ollama (100% FREE - Local)", "OpenAI (Free $5 credit)", "Google Gemini"],
        index=0,
        help="Ollama runs locally on your machine - completely free!",
    )
    
    use_ollama = provider.startswith("Ollama")
    use_openai = provider.startswith("OpenAI")
    
    if use_ollama:
        st.info("💡 **Ollama is 100% FREE!** Install from https://ollama.ai")
        model_options = [
            "llama3.2",
            "llama3.1",
            "mistral",
            "codellama",
            "deepseek-coder",
        ]
        selected_model = st.selectbox(
            "🤖 Model",
            model_options,
            index=0,
            help="llama3.2 is recommended. Make sure to run: ollama pull llama3.2",
        )
        ollama_url = st.text_input(
            "🌐 Ollama URL",
            value="http://localhost:11434",
            help="Default: http://localhost:11434",
        )
    elif use_openai:
        api_key_input = st.text_input(
            "🔑 OpenAI API Key",
            type="password",
            help="Get free $5 credit at https://platform.openai.com/api-keys",
            value=st.session_state.get("openai_api_key", ""),
        )
        st.session_state.openai_api_key = api_key_input
        
        model_options = [
            "gpt-4o-mini",
            "gpt-3.5-turbo",
            "gpt-4o",
        ]
        selected_model = st.selectbox(
            "🤖 Model",
            model_options,
            index=0,
            help="gpt-4o-mini is fastest and cheapest",
        )
    else:
        api_key_input = st.text_input(
            "🔑 Gemini API Key",
            type="password",
            help="Enter your Google Gemini API key",
            value=st.session_state.get("api_key", ""),
        )
        st.session_state.api_key = api_key_input

        model_options = [
            "gemini-2.0-flash",
            "gemini-2.5-flash",
            "gemini-2.5-pro",
            "gemini-pro-latest",
        ]
        selected_model = st.selectbox(
            "🤖 Model",
            model_options,
            index=0,
            help="Select the Gemini model to use",
        )

    st.markdown("---")
    st.markdown(
        "<p style='color: #888; font-size: 0.9rem;'>Relic uses a test-driven safety net approach to ensure refactored code maintains original behavior.</p>",
        unsafe_allow_html=True,
    )

# Main content
if use_ollama:
    # Ollama doesn't need API key, just check if it's running
    pass
elif use_openai and not st.session_state.get("openai_api_key"):
    st.warning("⚠️ Please enter your OpenAI API key in the sidebar to continue.")
    st.info("💡 **Free Option:** Get $5 free credit at https://platform.openai.com/api-keys")
    st.stop()
elif not use_openai and not use_ollama and not st.session_state.get("api_key"):
    st.warning("⚠️ Please enter your Gemini API key in the sidebar to continue.")
    st.stop()

# File upload
st.markdown(
    "<h3 style='color: #00FF94; margin-top: 2rem;'>📁 Upload Python File</h3>",
    unsafe_allow_html=True,
)

uploaded_file = st.file_uploader(
    "Choose a Python file to refactor",
    type=["py"],
    help="Upload a legacy Python file to refactor",
    label_visibility="collapsed",
)

if uploaded_file is not None:
    # Read uploaded file
    file_content = uploaded_file.read().decode("utf-8")
    st.session_state.original_code = file_content

    # Display original code
    st.markdown(
        "<h4 style='color: #00FF94; margin-top: 2rem;'>📝 Original Code</h4>",
        unsafe_allow_html=True,
    )
    st.code(file_content, language="python")

    # Refactor button
    col1, col2, col3 = st.columns([1, 1, 1])
    with col2:
        refactor_button = st.button(
            "🚀 Initialize Refactor",
            use_container_width=True,
            type="primary",
        )

    if refactor_button:
        st.session_state.is_refactoring = True
        st.session_state.refactored_code = None

        # Initialize AI client
        try:
            with st.spinner("Initializing AI client..."):
                if use_ollama:
                    ai_client = OllamaClient(
                        base_url=ollama_url,
                        model_name=selected_model,
                    )
                elif use_openai:
                    ai_client = OpenAIClient(
                        api_key=st.session_state.get("openai_api_key"),
                        model_name=selected_model,
                    )
                else:
                    ai_client = GeminiClient(
                        api_key=st.session_state.get("api_key"), model_name=selected_model
                    )

            # Show Lottie animation - using a reliable coding animation
            coding_lottie_urls = [
                "https://assets5.lottiefiles.com/packages/lf20_jcikwtux.json",
                "https://assets5.lottiefiles.com/packages/lf20_iv4isxv7.json",
                "https://lottie.host/embed/8c0b8c0b-8c0b-8c0b-8c0b-8c0b8c0b8c0b.json",
            ]
            
            lottie_animation = None
            for url in coding_lottie_urls:
                lottie_animation = load_lottie_url(url)
                if lottie_animation:
                    break
            
            if lottie_animation:
                st.markdown('<div class="lottie-container">', unsafe_allow_html=True)
                st_lottie(lottie_animation, height=300, key="lottie_animation")
                st.markdown('</div>', unsafe_allow_html=True)

            # Create temporary directory with git repo for refactoring
            with tempfile.TemporaryDirectory() as tmp_dir:
                tmp_path = Path(tmp_dir)
                
                # Initialize git repo in temp directory
                import subprocess
                subprocess.run(
                    ["git", "init"],
                    cwd=tmp_path,
                    capture_output=True,
                    check=False,
                )
                subprocess.run(
                    ["git", "config", "user.name", "Relic"],
                    cwd=tmp_path,
                    capture_output=True,
                    check=False,
                )
                subprocess.run(
                    ["git", "config", "user.email", "relic@example.com"],
                    cwd=tmp_path,
                    capture_output=True,
                    check=False,
                )
                
                # Create temp file
                tmp_file_path = tmp_path / uploaded_file.name
                safe_write_text(tmp_file_path, file_content)
                
                # Create initial commit
                subprocess.run(
                    ["git", "add", str(tmp_file_path)],
                    cwd=tmp_path,
                    capture_output=True,
                    check=False,
                )
                subprocess.run(
                    ["git", "commit", "-m", "Initial commit"],
                    cwd=tmp_path,
                    capture_output=True,
                    check=False,
                )

                try:
                    # Create refactor engine with temp directory as repo
                    refactor_engine = RefactorEngine(ai_client, repo_path=tmp_path)
                    
                    # Run refactoring
                    with st.spinner("🔄 Refactoring code... This may take a few minutes."):
                        refactor_engine.refactor_file(tmp_file_path)

                        # Read refactored code
                        refactored_code = safe_read_text(tmp_file_path)
                        st.session_state.refactored_code = refactored_code
                        st.session_state.is_refactoring = False

                        st.success("✅ Refactoring completed successfully!")

                except RefactorEngineError as e:
                    st.error(f"❌ Refactoring failed: {e}")
                    st.session_state.is_refactoring = False
                except Exception as e:
                    st.error(f"❌ Unexpected error: {e}")
                    st.session_state.is_refactoring = False

        except (GeminiClientError, AIClientError) as e:
            st.error(f"❌ Failed to initialize AI client: {e}")
            if use_ollama:
                st.error("""
                **Ollama Setup Instructions:**
                1. Install Ollama: https://ollama.ai
                2. Run: `ollama pull llama3.2`
                3. Make sure Ollama is running (it starts automatically after install)
                4. If using custom URL, make sure it's correct
                """)
            elif use_openai:
                st.info("💡 Make sure your OpenAI API key is valid. Get one at https://platform.openai.com/api-keys")
            st.session_state.is_refactoring = False

# Display results
if st.session_state.refactored_code:
    st.markdown(
        "<h3 style='color: #00FF94; margin-top: 2rem;'>✨ Refactored Code</h3>",
        unsafe_allow_html=True,
    )

    # Side-by-side comparison
    col1, col2 = st.columns(2)

    with col1:
        st.markdown(
            "<h5 style='color: #00FF94;'>Original</h5>",
            unsafe_allow_html=True,
        )
        st.code(
            st.session_state.original_code or "",
            language="python",
        )

    with col2:
        st.markdown(
            "<h5 style='color: #00FF94;'>Refactored</h5>",
            unsafe_allow_html=True,
        )
        st.code(st.session_state.refactored_code, language="python")

    # Download button
    st.markdown("---")
    col1, col2, col3 = st.columns([1, 1, 1])
    with col2:
        refactored_bytes = st.session_state.refactored_code.encode("utf-8")
        st.download_button(
            label="💾 Download Refactored Code",
            data=refactored_bytes,
            file_name=f"refactored_{uploaded_file.name}",
            mime="text/x-python",
            use_container_width=True,
        )
