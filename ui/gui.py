#==== ui/gui.py ====

import os
import sys
import subprocess
import threading
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox

from core.loaders.personality_loader import list_personalities, load_personality
from core.loaders.mode_loader import list_modes, load_mode
#from core.backends.transformers_backend import TransformersBackend
#from core.llm import LLMEngine
from core.settings import get_default_llm, get_default_profile
#----------------------------------------------------------------------
from core.paths import LLM_MODELS_DIR, STT_MODELS_DIR, TTS_MODELS_DIR
#----------------------------------------------------------------------
from core.profile_manager import ProfileManager, UserProfile
from core.engine_manager import EngineManager

from ui.mode_editor_panel import ModeEditorPanel
from ui.personality_editor_panel import PersonalityEditorPanel
from ui.scratchpad_frame import ScratchpadFrame
from ui.sessions_frame import SessionsFrame
from ui.docked_right_panel import DockManager
from ui.settings_panel import SettingsPanel
from ui.profile_creator import ProfileCreatorDialog
from ui.profile_switcher import ProfileSwitcherDialog


class AssistantGUI:
    def __init__(self, root, llm_engine):
        self.root = root
        self.root.title("Assistant personnel")
        self.root.geometry("1100x700")
        
        # Nouveau : gestionnaire de moteurs
        self.engines = EngineManager()

        
        # Alias locaux vers les moteurs (pour compatibilité avec le reste du code)
        self.llm = llm_engine
        self.engines.llm = llm_engine
        if llm_engine is not None and getattr(llm_engine.backend, "model_dir", None):
            self.engines.current_llm_name = os.path.basename(llm_engine.backend.model_dir)
        
        self._llm_loading = False
        self._current_llm_path = None
        
        self._pending_user_message = None
        
        self.stt = self.engines.stt
        self._stt_loading = False
        self._current_stt_path = None
        
        self.tts = self.engines.tts
        self._tts_loading = False
        self._current_tts_path = None

        self.current_profile: UserProfile | None = None

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        # Gestionnaire de profils
        self.profile_manager = ProfileManager()

        # ============================
        # Layout principal
        # ============================
        self.left_frame = tk.Frame(root, width=180, bg="#f0f0f0")
        self.left_frame.pack(side=tk.LEFT, fill=tk.Y)

        self.center_frame = tk.Frame(root)
        self.center_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # ============================
        # Notebook principal
        # ============================
        self.notebook = ttk.Notebook(self.center_frame)
        self.notebook.pack(fill=tk.BOTH, expand=True)

        # Onglets
        self.tab_conversation = tk.Frame(self.notebook)
        self.notebook.add(self.tab_conversation, text="Conversation")
        self.tab_conversation.grid_rowconfigure(0, weight=1)
        self.tab_conversation.grid_columnconfigure(0, weight=1)

        self.tab_profiles = tk.Frame(self.notebook)
        self.notebook.add(self.tab_profiles, text="Profils")

        self.tab_settings = tk.Frame(self.notebook)
        self.notebook.add(self.tab_settings, text="Paramètres")
        self.settings_panel = SettingsPanel(self.tab_settings, gui_reference=self)
        self.settings_panel.grid(row=0, column=0, sticky="nsew")

        self.tab_modes = tk.Frame(self.notebook)
        self.notebook.add(self.tab_modes, text="Modes")

        self.tab_personalities = tk.Frame(self.notebook)
        self.notebook.add(self.tab_personalities, text="Personnalités")

        # ============================
        # Zone conversation
        # ============================
        self.conversation_area = scrolledtext.ScrolledText(
            self.tab_conversation, wrap=tk.WORD, state="disabled"
        )
        self.conversation_area.grid(row=0, column=0, sticky="nsew", padx=10, pady=(10, 5))

        self.input_frame = tk.Frame(self.tab_conversation)
        self.input_frame.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 10))

        self.input_text = tk.Text(self.input_frame, height=3, wrap=tk.WORD)
        self.input_text.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.input_text.bind("<Return>", self.on_enter)
        self.input_text.bind("<Shift-Return>", self.on_shift_enter)

        self.send_button = tk.Button(self.input_frame, text="Envoyer", command=self.send_message)
        self.send_button.pack(side=tk.RIGHT, padx=(10, 0))

        # ============================
        # Données modes/personnalités
        # ============================
        self.available_modes = list_modes()
        self.available_personalities = list_personalities()

        self.current_mode = tk.StringVar(value=self.available_modes[0] if self.available_modes else "")
        self.current_personality = tk.StringVar(value=self.available_personalities[0] if self.available_personalities else "")

        # ============================
        # Barre latérale
        # ============================
        self.build_sidebar()

        # ============================
        # Éditeurs
        # ============================
        self.mode_editor_panel = ModeEditorPanel(self.tab_modes, self.refresh_modes)
        self.mode_editor_panel.grid(row=0, column=0, sticky="nsew")

        self.personality_editor_panel = PersonalityEditorPanel(self.tab_personalities, self.refresh_personalities)
        self.personality_editor_panel.grid(row=0, column=0, sticky="nsew")

        # ============================
        # Dock externe
        # ============================
        self.dock = DockManager(
            root=self.root,
            tabs={
                "Scratchpad": ScratchpadFrame,
                "Sessions": SessionsFrame,
            }
        )

        # ============================
        # Tentative de chargement du profil par défaut
        # ============================
        self.try_load_default_profile()

    # ============================
    # Barre latérale
    # ============================
    def build_sidebar(self):
        tk.Label(self.left_frame, text="Profil actif :", bg="#f0f0f0").pack(pady=(10, 0))

        self.current_profile_var = tk.StringVar(value="Invité")
        tk.Label(
            self.left_frame,
            textvariable=self.current_profile_var,
            bg="#f0f0f0",
            font=("Arial", 10, "bold")
        ).pack()

        tk.Button(self.left_frame, text="Changer de profil", command=self.open_profile_switcher).pack(pady=5)
        tk.Button(self.left_frame, text="Déconnexion", command=self.logout_profile).pack(pady=5)
        tk.Button(self.left_frame, text="Nouveau profil", command=self.open_profile_creator).pack(pady=5)

        tk.Label(self.left_frame, text="Mode :", bg="#f0f0f0").pack(anchor="w", padx=10, pady=(20, 0))
        self.mode_menu = ttk.Combobox(self.left_frame, textvariable=self.current_mode, values=self.available_modes)
        self.mode_menu.pack(fill=tk.X, padx=10)
        self.mode_menu.bind("<<ComboboxSelected>>", lambda e: self.update_system_prompt())

        tk.Label(self.left_frame, text="Personnalité :", bg="#f0f0f0").pack(anchor="w", padx=10, pady=(20, 0))
        self.personality_menu = ttk.Combobox(self.left_frame, textvariable=self.current_personality, values=self.available_personalities)
        self.personality_menu.pack(fill=tk.X, padx=10)
        self.personality_menu.bind("<<ComboboxSelected>>", lambda e: self.update_system_prompt())
        
        # ============================
        # Informations sur les modèles
        # ============================
        tk.Label(self.left_frame, text="Modèles :", bg="#f0f0f0").pack(anchor="w", padx=10, pady=(20, 0))

        self.model_info_frame = tk.Frame(self.left_frame, bg="#f0f0f0")
        self.model_info_frame.pack(anchor="w", padx=10, pady=(5, 0), fill=tk.X)

        # Label dynamique mis à jour par update_model_info_display()
        self.model_info_var = tk.StringVar(value="Aucun modèle chargé.")
        tk.Label(
            self.model_info_frame,
            textvariable=self.model_info_var,
            bg="#f0f0f0",
            justify="left",
            wraplength=160
        ).pack(anchor="w")


    # ============================
    # Conversation
    # ============================
    def send_message(self):
        # ====================================
        # 1) Charger le LLM au premier prompt
        # ====================================
        if self.llm is None:
            # Récupérer le message utilisateur
            user_input = self.input_text.get("1.0", tk.END).strip()
            if not user_input:
                return

            # Stocker le message pour l'envoyer après chargement
            self._pending_user_message = user_input
            self.input_text.delete("1.0", tk.END)

            # Déterminer le modèle à charger
            model_name = None

            # 1. Modèle enregistré dans le profil
            if self.current_profile and self.saved_llm_name:
                model_name = self.saved_llm_name

            # 2. Sinon modèle par défaut global
            if model_name is None:
                model_name = get_default_llm()

            # 3. Si aucun modèle n'est défini → demander confirmation
            if model_name is None:
                if not messagebox.askyesno(
                    "Aucun modèle défini",
                    "Aucun modèle LLM n'est défini pour ce profil.\n"
                    "Le modèle par défaut sera utilisé.\n"
                    "Souhaitez-vous continuer ?\n\n"
                    "Vous pouvez choisir un modèle dans Paramètres."
                ):
                    return
                model_name = get_default_llm()

            # Construire le chemin du modèle
            model_path = os.path.join(LLM_MODELS_DIR, model_name)
            if not os.path.isdir(model_path):
                messagebox.showerror("Erreur", f"Le modèle LLM « {model_name} » est introuvable.")
                return

            # Charger le modèle
            self.load_llm_model(model_path)
            return

        # ========================================
        # 2) LLM déjà chargé → envoyer le message
        # ========================================
        user_input = self.input_text.get("1.0", tk.END).strip()
        if not user_input:
            return

        sender_name = self.current_profile.display_name if self.current_profile else "Moi"
        self.append_message(sender_name, user_input)
        self.input_text.delete("1.0", tk.END)

        # Désactiver le bouton pendant la génération
        self.send_button.config(state="disabled")

        def do_generate():
            return self.llm.generate(user_input)

        def on_generated(response, error):
            self.send_button.config(state="normal")

            if error:
                messagebox.showerror("Erreur", f"Erreur lors de la génération :\n{error}")
                return

            self.append_message("Assistant", response)

        self.run_in_background(do_generate, on_done=on_generated)


    def append_message(self, sender, message):
        self.conversation_area.configure(state="normal")
        self.conversation_area.insert(tk.END, f"{sender} : \n{message}\n\n")
        self.conversation_area.configure(state="disabled")
        self.conversation_area.see(tk.END)

    # ============================
    # Entrée / Shift+Entrée
    # ============================
    def on_enter(self, event):
        if self.send_button['state'] == "disabled":
            return "break"
        self.send_message()
        return "break"

    def on_shift_enter(self, event):
        self.input_text.insert(tk.INSERT, "\n")
        return "break"

    # ============================
    # Rafraîchissement
    # ============================
    def refresh_personalities(self):
        self.available_personalities = list_personalities()
        self.personality_menu["values"] = self.available_personalities

    def refresh_modes(self):
        self.available_modes = list_modes()
        self.mode_menu["values"] = self.available_modes

    # ============================
    # Prompt système
    # ============================
    def update_system_prompt(self):
        if self.llm is None:
            return

        try:
            mode_name = self.current_mode.get()
            personality_name = self.current_personality.get()

            if not mode_name or not personality_name:
                return

            mode_data = load_mode(mode_name)
            personality_prompt = load_personality(personality_name)

            self.llm.apply_mode(mode_data, personality_prompt)
            
            # Retient les mode et personnalité utilisés par le profil
            if self.current_profile:
                self.update_profile_config(
                    last_used_mode=mode_name,
                    last_used_personality=personality_name
                )

        except Exception as e:
            messagebox.showerror("Erreur", f"Impossible de charger le mode/personnalité :\n{e}")


    # ====================================
    # Informations dans la barre latérale
    # ====================================
    def update_model_info_display(self):
        """
        Met à jour l'affichage des modèles dans la barre latérale.
        Affiche :
        - modèles enregistrés dans le profil
        - modèles actuellement chargés
        - messages utiles (sera chargé au premier prompt, redémarrage nécessaire, etc.)
        """

        lines = []

        # ============================
        # LLM
        # ============================
        saved_llm = self.saved_llm_name if hasattr(self, "saved_llm_name") else None
        loaded_llm = self.engines.current_llm_name
        if self.llm and getattr(self.llm.backend, "model_dir", None):
            loaded_llm = os.path.basename(self.llm.backend.model_dir)

        lines.append("LLM :")
        if saved_llm:
            if loaded_llm == saved_llm:
                lines.append(f"  • Enregistré : {saved_llm}")
                lines.append(f"  • Chargé : {loaded_llm}")
            else:
                lines.append(f"  • Enregistré : {saved_llm}")
                if loaded_llm:
                    lines.append(f"  • Chargé : {loaded_llm}")
                    lines.append("  → Redémarrage requis pour changer")
                else:
                    lines.append("  • Sera chargé au premier prompt")
        else:
            if loaded_llm:
                lines.append(f"  • Chargé : {loaded_llm}")
                lines.append("  • Aucun modèle enregistré")
            else:
                lines.append("  • Aucun modèle défini")

        lines.append("")  # ligne vide

        # ============================
        # STT
        # ============================
        saved_stt = self.saved_stt_name if hasattr(self, "saved_stt_name") else None
        loaded_stt = "chargé" if self.engines.stt else None

        lines.append("STT :")
        if saved_stt:
            if loaded_stt:
                lines.append(f"  • Enregistré : {saved_stt}")
                lines.append(f"  • Chargé : {saved_stt}")
            else:
                lines.append(f"  • Enregistré : {saved_stt}")
                lines.append("  • Sera chargé au besoin")
        else:
            if loaded_stt:
                lines.append("  • Chargé (aucun modèle enregistré)")
            else:
                lines.append("  • Aucun modèle défini")

        lines.append("")

        # ============================
        # TTS
        # ============================
        saved_tts = self.saved_tts_name if hasattr(self, "saved_tts_name") else None
        loaded_tts = "chargé" if self.engines.tts else None

        lines.append("TTS :")
        if saved_tts:
            if loaded_tts:
                lines.append(f"  • Enregistré : {saved_tts}")
                lines.append(f"  • Chargé : {saved_tts}")
            else:
                lines.append(f"  • Enregistré : {saved_tts}")
                lines.append("  • Sera chargé au besoin")
        else:
            if loaded_tts:
                lines.append("  • Chargé (aucun modèle enregistré)")
            else:
                lines.append("  • Aucun modèle défini")

        # ============================
        # Mise à jour du label
        # ============================
        self.model_info_var.set("\n".join(lines))


# =======================================
# ║        CHARGEMENT DES MODÈLES       ║
# =======================================
    # ============================
    # Chargement LLM
    # ============================
    def load_llm_model(self, model_path):
        # Si un chargement est déjà en cours, on ignore
        if self._llm_loading:
            messagebox.showinfo("Modèle", "Un modèle est déjà en cours de chargement.")
            return

        # Si le même modèle est déjà chargé, on ne refait rien
        if (
            self.engines.llm is not None
            and getattr(self.engines.llm.backend, "model_dir", None)
            and os.path.abspath(self.engines.llm.backend.model_dir) == os.path.abspath(model_path)
        ):
            return

        self._llm_loading = True
        self._current_llm_path = model_path
        self.send_button.config(state="disabled")

        def do_load():
            # Toute la logique de création du backend/LLMEngine est dans EngineManager
            return self.engines.load_llm_from_path(
                model_path=model_path,
                max_tokens=512,
                use_4bit=True,
            )

        def on_loaded(llm_engine, error):
            self._llm_loading = False
            # Réactiver seulement si aucun message n'est en attente
            if not self._pending_user_message:
                self.send_button.config(state="normal")

            if error:
                messagebox.showerror("Erreur", f"Impossible de charger le modèle LLM :\n{error}")
                return

            # Synchroniser les alias locaux
            self.llm = llm_engine

            messagebox.showinfo("Modèle chargé", f"Modèle LLM chargé : {model_path}")
            self.update_model_info_display()
            
            # Si un message était en attente → on le renvoie maintenant
            if self._pending_user_message:
                msg = self._pending_user_message
                self._pending_user_message = None

                sender_name = self.current_profile.display_name if self.current_profile else "Moi"
                self.append_message(sender_name, msg)

                self.send_button.config(state="disabled")

                def do_generate():
                    return self.llm.generate(msg)

                def on_generated(response, error):
                    self.send_button.config(state="normal")
                    if error:
                        messagebox.showerror("Erreur", f"Erreur lors de la génération :\n{error}")
                        return
                    self.append_message("Assistant", response)

                self.run_in_background(do_generate, on_done=on_generated)

            # Mettre à jour la config du profil
            if self.current_profile:
                model_name = os.path.basename(model_path)
                self.update_profile_config(last_used_llm=model_name)

            # Recharger les valeurs enregistrées du profil
            if self.current_profile:
                cfg = self.profile_manager.load_profile_config(self.current_profile.username)
                self.saved_llm_name = cfg.get("last_used_llm")

            self.update_model_info_display()

        self.run_in_background(do_load, on_done=on_loaded)
        
    
    # ============================
    # Chargement STT
    # ============================
    def load_stt_model(self, model_name):
        if self._stt_loading:
            return
        self._stt_loading = True

        def do_load():
            return self.engines.load_stt(model_name=model_name)

        def on_loaded(backend, error):
            self._stt_loading = False
            if error:
                messagebox.showerror("STT", f"Erreur :\n{error}")
                return

            # Synchroniser l’alias local
            self.stt = backend
            self.update_model_info_display()
            
            if self.current_profile:
                self.update_profile_config(last_used_stt=model_name)
            
            messagebox.showinfo("STT", "Modèle STT chargé.")
            
            # Recharger les valeurs enregistrées du profil
            if self.current_profile:
                cfg = self.profile_manager.load_profile_config(self.current_profile.username)
                self.saved_stt_name = cfg.get("last_used_stt")

            self.update_model_info_display()

        self.run_in_background(do_load, on_done=on_loaded)


    # ============================
    # Chargement TTS
    # ============================
    def load_tts_model(self, model_name):
        if self._tts_loading:
            return
        self._tts_loading = True

        def do_load():
            return self.engines.load_tts(model_name=model_name)

        def on_loaded(backend, error):
            self._tts_loading = False
            if error:
                messagebox.showerror("TTS", f"Erreur :\n{error}")
                return

            # Synchroniser l’alias local
            self.tts = backend
            self.update_model_info_display()
            
            if self.current_profile:
                self.update_profile_config(last_used_tts=model_name)

            messagebox.showinfo("TTS", "Modèle TTS chargé.")
            
            # Recharger les valeurs enregistrées du profil
            if self.current_profile:
                cfg = self.profile_manager.load_profile_config(self.current_profile.username)
                self.saved_tts_name = cfg.get("last_used_tts")

            self.update_model_info_display()

        self.run_in_background(do_load, on_done=on_loaded)


    # =========================
    # Déchargement des modèles
    # =========================
    def unload_llm_model(self):
        self.engines.unload_llm()
        self.llm = None
        messagebox.showinfo("LLM", "Modèle LLM déchargé.")

    def unload_stt_model(self):
        self.engines.unload_stt()
        self.stt = None
        messagebox.showinfo("STT", "Modèle STT déchargé.")

    def unload_tts_model(self):
        self.engines.unload_tts()
        self.tts = None
        messagebox.showinfo("TTS", "Modèle TTS déchargé.")
        

    # ============================
    # Profils
    # ============================
    def try_load_default_profile(self):
        default_profile = get_default_profile()
        if not default_profile:
            return

        from core.settings import load_config
        cfg_global = load_config()
        remember_pw = cfg_global.get("remember_password", False)

        password = None
        if remember_pw:
            try:
                password = self.profile_manager.load_remembered_password(default_profile)
            except Exception:
                password = None

        # Si un mot de passe est requis mais non retenu → demander à l'utilisateur
        if password is None:
            from ui.profile_password_prompt import PasswordPrompt

            def on_submit(pw):
                try:
                    profile = self.profile_manager.load_profile(default_profile, password=pw)
                    self.set_current_profile(profile)
                    return True # mot de passe valide
                except Exception as e:
                    if "mot de passe" in str(e).lower() or "password" in str(e).lower():
                        messagebox.showerror("Mot de passe incorrect", "Le mot de passe est incorrect.")
                    else:
                        messagebox.showerror("Erreur", f"Impossible de charger le profil :\n{e}")
                    return False # mot de passe incorrect
                    
            PasswordPrompt(self.root, default_profile, on_submit)
            return

        # Sinon → chargement normal
        try:
            profile = self.profile_manager.load_profile(default_profile, password=password)
            self.set_current_profile(profile)
        except Exception as e:
            messagebox.showwarning(
                "Profil",
                f"Impossible de charger le profil par défaut « {default_profile} » :\n{e}"
            )    
    

    def set_current_profile(self, profile):
        if self.current_profile and self.current_profile.username == profile.username:
            return  # déjà actif

        self.current_profile = profile
        self.current_profile_var.set(profile.username)
        self.restore_profile_state()
        self.update_model_info_display()


    def restore_profile_state(self):
        """
        Restaure l'état du profil (mode, personnalité, etc.)
        mais NE CHARGE AUCUN MODÈLE automatiquement.
        """

        if not self.current_profile:
            return

        # Charger la configuration du profil
        cfg = self.profile_manager.load_profile_config(self.current_profile.username)

        # On lit les modèles enregistrés, mais on ne les charge pas ici
        self.saved_llm_name = cfg.get("last_used_llm")
        self.saved_stt_name = cfg.get("last_used_stt")
        self.saved_tts_name = cfg.get("last_used_tts")

        # Restaurer le mode
        last_mode = cfg.get("last_used_mode")
        if last_mode and last_mode in self.available_modes:
            self.current_mode.set(last_mode)

        # Restaurer la personnalité
        last_personality = cfg.get("last_used_personality")
        if last_personality and last_personality in self.available_personalities:
            self.current_personality.set(last_personality)

        # Appliquer le prompt système
        self.update_system_prompt()

        # Mettre à jour l'affichage des modèles dans la barre latérale
        if hasattr(self, "update_model_info_display"):
            self.update_model_info_display()
        

    def open_profile_creator(self):
        def on_created(profile: UserProfile):
            self.set_current_profile(profile)

        ProfileCreatorDialog(self.root, self.profile_manager, on_created_callback=on_created)


    def open_profile_switcher(self):
        # Si un modèle est chargé → redémarrage nécessaire
        if self.engines.any_model_loaded():
            if not messagebox.askyesno(
                "Redémarrage nécessaire",
                "Un modèle est actuellement chargé en mémoire.\n"
                "Changer de profil nécessite de redémarrer l'application.\n"
                "Voulez-vous continuer ?"
            ):
                return

            # Redémarrage immédiat
            self.restart_application()
            return

        # Sinon → aucun modèle n'est chargé → switch normal
        from ui.profile_switcher import ProfileSwitcherDialog

        def on_switched(profile):
            self.set_current_profile(profile)

        ProfileSwitcherDialog(
            parent=self.root,
            profile_manager=self.profile_manager,
            current_profile_name=self.current_profile.username if self.current_profile else "",
            on_switch_callback=on_switched
        )


    # Mise à jour de la configuration du profil lorsque changement dans les paramètres
    def update_profile_config(self, **kwargs):
        if not self.current_profile:
            return

        cfg = self.profile_manager.load_profile_config(self.current_profile.username)
        cfg.update(kwargs)
        self.profile_manager.save_profile_config(self.current_profile.username, cfg)
        
        # Rafraîchir les valeurs en mémoire
        self.saved_llm_name = cfg.get("last_used_llm")
        self.saved_stt_name = cfg.get("last_used_stt")
        self.saved_tts_name = cfg.get("last_used_tts")

        # Mettre à jour l'affichage
        self.update_model_info_display()

    def logout_profile(self):
        if not self.current_profile:
            messagebox.showinfo("Déconnexion", "Aucun profil n'est actuellement connecté.")
            return
            
        if not messagebox.askyesno("Confirmation", "Voulez-vous vraiment vous déconnecter ?"): 
            return

        # Réinitialiser l'état
        self.current_profile = None
        self.current_profile_var.set("Invité")
        self.saved_llm_name = None
        self.saved_stt_name = None
        self.saved_tts_name = None
        self.update_model_info_display()

        # Effacer le profil par défaut dans config.json
        from core.settings import set_default_profile
        set_default_profile(profile_name=None, remember_profile=False, remember_password=False)

        # Optionnel : décharger le LLM ? → pas nécessaire : on peut garder le LLM chargé si on veut continuer à l'utiliser (mais je garde ce petit bout de code quand même :p)
        # self.llm = None
        
        messagebox.showinfo("Déconnexion", "Vous êtes maintenant déconnecté.")


    # ============================
    # Fermeture
    # ============================
    def on_close(self):
        try:
            if hasattr(self, "dock") and self.dock is not None:
                self.dock.shutdown()
        except Exception:
            pass

        self.root.destroy()


    # ========================================================
    # Multi-threading (pour éviter que le programme "ne réponde pas"
    # ========================================================
    def run_in_background(self, func, on_done=None, *args, **kwargs):
        """
        Exécute `func(*args, **kwargs)` dans un thread séparé.
        Si on_done est fourni, il sera appelé dans le thread Tkinter avec le résultat ou l'exception.
        """

        def worker():
            try:
                result = func(*args, **kwargs)
                error = None
            except Exception as e:
                result = None
                error = e

            if on_done:
                # Revenir dans le thread Tkinter
                self.root.after(0, on_done, result, error)

        threading.Thread(target=worker, daemon=True).start()


    # =========================
    # Redémarrage du programme
    # =========================
    def restart_application(self):
        python = sys.executable
        script = sys.argv[0]

        # Lancer la nouvelle instance AVANT de fermer l'actuelle
        subprocess.Popen([python, script])

        # Fermer proprement l'UI (dock + fenêtre)
        try:
            self.on_close()
        except Exception:
            pass

        # Terminer le processus sans repasser par Tkinter
        os._exit(0)


# ==== fin du fichier ====


