"""
Musica no Chat - digita letras de musica no chat do jogo (feito pro Block Strike no MSI App Player).

Atalhos globais (funcionam com o jogo em foco):
  F7  -> grava a posicao do mouse como a caixa de texto do chat
  F8  -> toca / pausa
  F9  -> para (volta pro comeco)
  F10 -> proxima musica
"""

import ctypes
import json
import os
import queue
import re
import sys
import threading
import time
import tkinter as tk
import urllib.parse
import urllib.request
from tkinter import messagebox, ttk

try:
    import pyperclip
    from pynput import keyboard, mouse
except ImportError:
    print("Faltam dependencias. Rode:  pip install -r requirements.txt")
    sys.exit(1)

PASTA = os.path.dirname(os.path.abspath(__file__))
ARQ_CONFIG = os.path.join(PASTA, "config.json")
PASTA_LETRAS = os.path.join(PASTA, "letras")
API_LETRAS = "https://lrclib.net/api/search?q="

CONFIG_PADRAO = {
    "modo": "colar",              # "colar" (Ctrl+V, aceita acento) ou "digitar" (tecla por tecla)
    "abrir_chat": "nenhum",       # "nenhum", "tecla" ou "clique"
    "tecla_chat": "t",            # usada se abrir_chat = "tecla"
    "posicao_clique": None,       # caixa de texto do chat, gravada com F7
    "espera_apos_abrir": 0.4,     # segundos esperando o chat abrir depois do clique
    "espera_entre_linhas": 2.0,   # modo intervalo fixo
    "adiantar": 1.0,              # modo ritmo: manda a linha X segundos antes (compensa o tempo de digitar)
    "juntar_linhas": False,       # modo ritmo: linhas muito proximas saem juntas com " / "
    "atraso_maximo": 0,           # modo ritmo: pula linha que atrasaria mais que isso (0 = nunca pula)
    "limpar_campo": True,        # Ctrl+A antes de colar, pra nao grudar com mensagem recusada
    "ritmo": True,                # usa o tempo da musica quando a letra tem
    "pular_introducao": True,     # modo ritmo: nao espera a introducao da musica
    "espera_inicio": 3.0,         # ...a primeira linha sai esses segundos depois do F8
    "anunciar": True,             # manda o nome da musica antes da letra
    "texto_anuncio": "Tocando agora: {musica}",
    "atraso_por_tecla": 0.03,     # so no modo "digitar"
    "max_caracteres": 100,        # limite do chat do Block Strike
    "teclas_enviar": ["tab", "enter"],  # o Block Strike so envia com Tab + Enter
    "sempre_no_topo": False,
}

teclado = keyboard.Controller()
rato = mouse.Controller()


# ---------------------------------------------------------------- config

def carregar_config():
    cfg = dict(CONFIG_PADRAO)
    if os.path.exists(ARQ_CONFIG):
        with open(ARQ_CONFIG, encoding="utf-8") as f:
            cfg.update(json.load(f))
    salvar_config(cfg)
    return cfg


def salvar_config(cfg):
    with open(ARQ_CONFIG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)


# ---------------------------------------------------------------- letras

RE_TEMPO = re.compile(r"\[(\d+):(\d+(?:[.:]\d+)?)\]")


def nome_seguro(nome):
    return "".join(c for c in nome if c not in '\\/:*?"<>|').strip()


def listar_musicas():
    """Nome da musica -> caminho do arquivo (prefere .lrc, que tem ritmo)."""
    os.makedirs(PASTA_LETRAS, exist_ok=True)
    musicas = {}
    for arq in sorted(os.listdir(PASTA_LETRAS)):
        base, ext = os.path.splitext(arq)
        ext = ext.lower()
        if ext not in (".txt", ".lrc"):
            continue
        if ext == ".lrc" or base not in musicas:
            musicas[base] = os.path.join(PASTA_LETRAS, arq)
    return dict(sorted(musicas.items(), key=lambda kv: kv[0].lower()))


def limpar_letra(texto):
    """Tira marcacoes tipo [Refrão], (2x) e linhas vazias de letra copiada de site."""
    linhas = []
    for l in texto.splitlines():
        l = l.strip()
        if not l or re.fullmatch(r"[\[\(].*[\]\)]", l):
            continue
        linhas.append(l)
    return "\n".join(linhas)


def carregar_letra(caminho):
    """Devolve lista de (tempo_em_segundos ou None, texto)."""
    with open(caminho, encoding="utf-8") as f:
        texto = f.read()
    if caminho.lower().endswith(".lrc"):
        linhas = []
        for l in texto.splitlines():
            tempos = RE_TEMPO.findall(l)
            frase = RE_TEMPO.sub("", l).strip()
            if not tempos or not frase:
                continue
            for m, s in tempos:
                linhas.append((int(m) * 60 + float(s.replace(":", ".")), frase))
        linhas.sort(key=lambda x: x[0])
        return linhas
    return [(None, l) for l in limpar_letra(texto).splitlines()]


def quebrar(linha, maximo):
    """Quebra linhas longas em pedacos sem cortar palavras."""
    if len(linha) <= maximo:
        return [linha]
    pedacos, atual = [], ""
    for palavra in linha.split():
        if atual and len(atual) + 1 + len(palavra) > maximo:
            pedacos.append(atual)
            atual = palavra
        else:
            atual = f"{atual} {palavra}".strip()
    if atual:
        pedacos.append(atual)
    return [p[:maximo] for p in pedacos]


def preparar_mensagens(linhas, cfg, ritmo, titulo=None):
    """Transforma as linhas da letra nas mensagens que vao pro chat."""
    msgs = _juntar_linhas(linhas, cfg, ritmo)
    if ritmo and msgs:
        primeira, alvo = msgs[0][0], cfg["espera_inicio"]
        desloca = 0
        if cfg["pular_introducao"] and primeira > alvo:
            desloca = primeira - alvo   # nao espera a introducao inteira
        elif titulo and cfg["anunciar"] and primeira < alvo:
            desloca = primeira - alvo   # da espaco pro nome da musica sair antes
        if desloca:
            msgs = [(t - desloca, texto) for t, texto in msgs]
    if titulo and cfg["anunciar"]:
        anuncio = cfg["texto_anuncio"].format(musica=titulo)[:cfg["max_caracteres"]]
        msgs.insert(0, (0.0 if ritmo else None, anuncio))
    return msgs


def _juntar_linhas(linhas, cfg, ritmo):
    maximo = cfg["max_caracteres"]
    if not ritmo:
        msgs = []
        for _, texto in linhas:
            msgs.extend((None, p) for p in quebrar(texto, maximo))
        return msgs

    # ritmo: junta linhas muito proximas numa mensagem so (o chat nao aguenta spam)
    msgs = []
    for t, texto in linhas:
        if msgs:
            t0, anterior = msgs[-1]
            junto = f"{anterior} / {texto}"
            # +1s porque enviar (clicar, colar, Tab+Enter) tambem leva tempo
            if (cfg["juntar_linhas"] and t - t0 < cfg["espera_entre_linhas"] + 1.0
                    and len(junto) <= maximo):
                msgs[-1] = (t0, junto)
                continue
        for p in quebrar(texto, maximo):
            msgs.append((t, p))
    return msgs


def buscar_letras(termo):
    req = urllib.request.Request(API_LETRAS + urllib.parse.quote(termo),
                                 headers={"User-Agent": "MusicaNoChat/1.0"})
    with urllib.request.urlopen(req, timeout=15) as r:
        dados = json.load(r)
    return [d for d in dados if d.get("syncedLyrics") or d.get("plainLyrics")]


# ---------------------------------------------------------------- teclado / mouse

def apertar(tecla):
    teclado.press(tecla)
    time.sleep(0.03)
    teclado.release(tecla)


def enviar_linha(texto, cfg):
    if cfg["abrir_chat"] == "tecla":
        apertar(cfg["tecla_chat"])
        time.sleep(cfg["espera_apos_abrir"])
    elif cfg["abrir_chat"] == "clique" and cfg["posicao_clique"]:
        rato.position = tuple(cfg["posicao_clique"])
        time.sleep(0.05)
        rato.click(mouse.Button.left)
        time.sleep(cfg["espera_apos_abrir"])

    if cfg["limpar_campo"]:
        # se o jogo recusou a mensagem anterior (anti-spam), ela ainda ta na caixa:
        # seleciona tudo pra nova mensagem substituir em vez de grudar
        with teclado.pressed(keyboard.Key.ctrl):
            apertar("a")
        time.sleep(0.05)

    if cfg["modo"] == "colar":
        pyperclip.copy(texto)
        time.sleep(0.05)
        with teclado.pressed(keyboard.Key.ctrl):
            apertar("v")
        time.sleep(0.15)
    else:
        for c in texto:
            teclado.type(c)
            time.sleep(cfg["atraso_por_tecla"])
    time.sleep(0.1)
    for nome in cfg["teclas_enviar"]:
        apertar(getattr(keyboard.Key, nome, None) or nome)
        time.sleep(0.08)


# ---------------------------------------------------------------- motor

class Motor(threading.Thread):
    """Manda as mensagens pro chat numa thread separada, sem travar a janela."""

    def __init__(self, cfg, eventos):
        super().__init__(daemon=True)
        self.cfg = cfg
        self.eventos = eventos      # fila de avisos pra janela
        self.msgs = []
        self.ritmo = False
        self.pos = 0
        self.inicio = 0.0           # relogio da musica (modo ritmo)
        self.pausado_em = None
        self.ultimo_envio = 0.0
        self.tocando = threading.Event()
        self.lock = threading.Lock()

    def carregar(self, msgs, ritmo):
        self.tocando.clear()
        with self.lock:
            self.msgs, self.ritmo, self.pos, self.pausado_em = msgs, ritmo, 0, None
        self.eventos.put(("estado", "pronto"))

    def tocar(self):
        with self.lock:
            if not self.msgs:
                return
            agora = time.time()
            if self.ritmo:
                if self.pausado_em is not None:
                    self.inicio = agora - self.pausado_em
                elif self.pos == 0:
                    self.inicio = agora
                else:  # comecando do meio: a linha atual sai na hora
                    self.inicio = agora - self.msgs[self.pos][0] + self.cfg["adiantar"]
            self.pausado_em = None
        self.tocando.set()
        self.eventos.put(("estado", "tocando"))

    def pausar(self):
        with self.lock:
            if self.tocando.is_set() and self.ritmo:
                self.pausado_em = time.time() - self.inicio
        self.tocando.clear()
        self.eventos.put(("estado", "pausado"))

    def parar(self):
        self.tocando.clear()
        with self.lock:
            self.pos, self.pausado_em = 0, None
        self.eventos.put(("estado", "parado"))
        self.eventos.put(("linha", -1))

    def pular_para(self, i):
        self.tocando.clear()
        with self.lock:
            self.pos, self.pausado_em = i, None
        self.eventos.put(("estado", "pausado"))
        self.eventos.put(("linha", i))

    def _esperar_ate(self, alvo):
        while time.time() < alvo:
            if not self.tocando.is_set():
                return False
            time.sleep(0.02)
        return True

    def run(self):
        while True:
            if not self.tocando.wait(0.2):
                continue
            with self.lock:
                if self.pos >= len(self.msgs):
                    self.tocando.clear()
                    self.pos, self.pausado_em = 0, None
                    self.eventos.put(("estado", "fim"))
                    continue
                i, (t, texto) = self.pos, self.msgs[self.pos]
                # nunca manda antes do anti-spam do jogo liberar
                alvo = self.ultimo_envio + self.cfg["espera_entre_linhas"] if i > 0 else 0
                if self.ritmo:
                    no_tempo = self.inicio + t - self.cfg["adiantar"]
                    # anti-spam deixaria essa linha muito atrasada: pula pra nao sair do ritmo
                    # (a ultima linha nunca e pulada)
                    if (self.cfg["atraso_maximo"] and alvo - no_tempo > self.cfg["atraso_maximo"]
                            and i < len(self.msgs) - 1):
                        self.pos = i + 1
                        continue
                    alvo = max(alvo, no_tempo)
            if not self._esperar_ate(alvo):
                continue
            with self.lock:
                if self.pos != i:      # pulou de linha enquanto esperava
                    continue
            self.eventos.put(("linha", i))
            try:
                enviar_linha(texto, self.cfg)
            except Exception as e:  # noqa: BLE001
                self.eventos.put(("erro", f"Erro ao enviar: {e}"))
            self.ultimo_envio = time.time()
            with self.lock:
                if self.pos == i:
                    self.pos = i + 1


# ---------------------------------------------------------------- janela

class App:
    def __init__(self, root):
        self.root = root
        self.cfg = carregar_config()
        self.eventos = queue.Queue()
        self.motor = Motor(self.cfg, self.eventos)
        self.motor.start()
        self.musicas = {}
        self.atual = None          # nome da musica carregada
        self.linhas = []           # linhas cruas da letra
        self.tem_ritmo = False
        self.contagem_id = None

        root.title("Música no Chat")
        root.geometry("820x560")
        root.minsize(700, 480)
        root.attributes("-topmost", self.cfg["sempre_no_topo"])
        self._montar()
        self.atualizar_lista()
        self._mostrar_chat()

        if not ctypes.windll.shell32.IsUserAnAdmin():
            self.status("Rodando SEM administrador: as teclas não vão chegar no jogo. Abra pelo iniciar.bat.",
                        erro=True)

        self.ouvinte = keyboard.Listener(on_press=self._tecla_global)
        self.ouvinte.start()
        root.after(100, self._processar_eventos)

    # ---------- layout
    def _montar(self):
        estilo = ttk.Style()
        estilo.configure("Grande.TButton", font=("Segoe UI", 11, "bold"), padding=6)

        principal = ttk.Frame(self.root, padding=10)
        principal.pack(fill="both", expand=True)
        principal.columnconfigure(1, weight=1)
        principal.rowconfigure(0, weight=1)

        # coluna das musicas
        esq = ttk.Frame(principal)
        esq.grid(row=0, column=0, sticky="nsw", padx=(0, 10))
        ttk.Label(esq, text="Músicas", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        self.lista = tk.Listbox(esq, width=32, activestyle="none", font=("Segoe UI", 10),
                                exportselection=False)
        self.lista.pack(fill="y", expand=True, pady=4)
        self.lista.bind("<<ListboxSelect>>", lambda e: self._selecionar_da_lista())
        ttk.Button(esq, text="🔍 Buscar letra", command=self.janela_buscar).pack(fill="x", pady=2)
        ttk.Button(esq, text="📋 Colar letra", command=self.janela_colar).pack(fill="x", pady=2)
        ttk.Button(esq, text="🗑 Apagar", command=self.apagar).pack(fill="x", pady=2)

        # coluna da letra
        dir_ = ttk.Frame(principal)
        dir_.grid(row=0, column=1, sticky="nsew")
        dir_.columnconfigure(0, weight=1)
        dir_.rowconfigure(1, weight=1)
        self.titulo = ttk.Label(dir_, text="Escolha uma música", font=("Segoe UI", 12, "bold"))
        self.titulo.grid(row=0, column=0, sticky="w")
        self.letra = tk.Listbox(dir_, activestyle="none", font=("Segoe UI", 10),
                                selectbackground="#2b7de9", exportselection=False)
        self.letra.grid(row=1, column=0, sticky="nsew", pady=4)
        self.letra.bind("<Double-Button-1>", lambda e: self._pular_para_clicada())
        ttk.Label(dir_, text="Dois cliques numa linha pra começar dali.",
                  foreground="#777").grid(row=2, column=0, sticky="w")

        # controles
        ctrl = ttk.Frame(principal)
        ctrl.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self.bt_tocar = ttk.Button(ctrl, text="▶ Tocar (F8)", style="Grande.TButton",
                                   command=self.botao_tocar)
        self.bt_tocar.pack(side="left")
        ttk.Button(ctrl, text="■ Parar (F9)", style="Grande.TButton",
                   command=self.motor.parar).pack(side="left", padx=6)

        self.var_ritmo = tk.BooleanVar(value=self.cfg["ritmo"])
        self.ck_ritmo = ttk.Checkbutton(ctrl, text="Ritmo da música", variable=self.var_ritmo,
                                        command=self._mudou_ritmo)
        self.ck_ritmo.pack(side="left", padx=(14, 0))

        self.var_pular = tk.BooleanVar(value=self.cfg["pular_introducao"])
        self.ck_pular = ttk.Checkbutton(ctrl, text="Pular introdução", variable=self.var_pular,
                                        command=lambda: self._mudou_opcao("pular_introducao",
                                                                          self.var_pular))
        self.ck_pular.pack(side="left", padx=(10, 0))

        self.var_anunciar = tk.BooleanVar(value=self.cfg["anunciar"])
        ttk.Checkbutton(ctrl, text="Falar o nome da música", variable=self.var_anunciar,
                        command=lambda: self._mudou_opcao("anunciar", self.var_anunciar)
                        ).pack(side="left", padx=(10, 0))

        self.var_topo = tk.BooleanVar(value=self.cfg["sempre_no_topo"])
        ttk.Checkbutton(ctrl, text="Janela sempre no topo", variable=self.var_topo,
                        command=self._mudou_topo).pack(side="right")

        # ajustes
        aj = ttk.Frame(principal)
        aj.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self.var_intervalo = tk.DoubleVar(value=self.cfg["espera_entre_linhas"])
        self.var_adiantar = tk.DoubleVar(value=self.cfg["adiantar"])
        self.lb_intervalo = self._controle(aj, "Intervalo mínimo", self.var_intervalo,
                                           1.0, 6.0, "espera_entre_linhas")
        self.lb_adiantar = self._controle(aj, "Adiantar (ritmo)", self.var_adiantar,
                                          0.0, 3.0, "adiantar")

        chat = ttk.Frame(principal)
        chat.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self.lb_chat = ttk.Label(chat)
        self.lb_chat.pack(side="left")

        self.lb_status = ttk.Label(principal, text="", foreground="#555")
        self.lb_status.grid(row=4, column=0, columnspan=2, sticky="w", pady=(8, 0))

    def _controle(self, pai, texto, var, minimo, maximo, chave):
        f = ttk.Frame(pai)
        f.pack(side="left", padx=(0, 20))
        ttk.Label(f, text=texto).pack(side="left")
        valor = ttk.Label(f, width=5)

        def mudou(_=None):
            v = round(var.get() * 2) / 2   # passos de 0,5s
            var.set(v)
            valor.config(text=f"{v:.1f}s")
            if self.cfg[chave] != v:
                self.cfg[chave] = v
                salvar_config(self.cfg)
                # o intervalo muda quais linhas saem juntas no modo ritmo
                if chave == "espera_entre_linhas" and self.atual and not self.motor.tocando.is_set():
                    self._preparar()

        ttk.Scale(f, from_=minimo, to=maximo, variable=var, length=150,
                  command=mudou).pack(side="left", padx=4)
        valor.pack(side="left")
        mudou()
        return valor

    # ---------- musicas
    def atualizar_lista(self, selecionar=None):
        self.musicas = listar_musicas()
        self.lista.delete(0, "end")
        for nome, caminho in self.musicas.items():
            marca = "♪ " if caminho.lower().endswith(".lrc") else "    "
            self.lista.insert("end", marca + nome)
        alvo = selecionar or self.atual
        nomes = list(self.musicas)
        if alvo in nomes:
            i = nomes.index(alvo)
            self.lista.selection_clear(0, "end")
            self.lista.selection_set(i)
            self.lista.see(i)
            self.carregar(alvo)
        elif not nomes:
            self.titulo.config(text="Nenhuma música ainda: use 🔍 Buscar letra")

    def _selecionar_da_lista(self):
        sel = self.lista.curselection()
        if sel:
            self.carregar(list(self.musicas)[sel[0]])

    def carregar(self, nome):
        try:
            self.linhas = carregar_letra(self.musicas[nome])
        except Exception as e:  # noqa: BLE001
            self.status(f"Não consegui abrir {nome}: {e}", erro=True)
            return
        self.atual = nome
        self.tem_ritmo = bool(self.linhas) and self.linhas[0][0] is not None
        self.ck_ritmo.state(["!disabled"] if self.tem_ritmo else ["disabled"])
        self._preparar()

    def _usa_ritmo(self):
        return self.tem_ritmo and self.var_ritmo.get()

    def _preparar(self):
        ritmo = self._usa_ritmo()
        self.ck_pular.state(["!disabled"] if ritmo else ["disabled"])
        msgs =preparar_mensagens(self.linhas, self.cfg, ritmo, self.atual)
        self.motor.carregar(msgs, ritmo)
        self.letra.delete(0, "end")
        for t, texto in msgs:
            if t is not None:
                self.letra.insert("end", f"{int(t // 60)}:{int(t % 60):02d}   {texto}")
            else:
                self.letra.insert("end", texto)
        tipo = "♪ no ritmo" if ritmo else ("intervalo fixo" if self.tem_ritmo else "sem ritmo")
        self.titulo.config(text=f"{self.atual}  ·  {len(msgs)} mensagens  ·  {tipo}")

    def _mudou_ritmo(self):
        self.cfg["ritmo"] = self.var_ritmo.get()
        salvar_config(self.cfg)
        if self.atual:
            self._preparar()

    def _mudou_opcao(self, chave, var):
        self.cfg[chave] = var.get()
        salvar_config(self.cfg)
        if self.atual:
            self._preparar()

    def _mudou_topo(self):
        self.cfg["sempre_no_topo"] = self.var_topo.get()
        self.root.attributes("-topmost", self.cfg["sempre_no_topo"])
        salvar_config(self.cfg)

    def _pular_para_clicada(self):
        sel = self.letra.curselection()
        if sel:
            self._cancelar_contagem()
            self.motor.pular_para(sel[0])
            self.status("Aperte F8 (com o jogo aberto) pra começar dessa linha.")

    def apagar(self):
        if not self.atual:
            return
        if not messagebox.askyesno("Apagar", f"Apagar a música \"{self.atual}\"?"):
            return
        self.motor.parar()
        os.remove(self.musicas[self.atual])
        self.atual, self.linhas = None, []
        self.letra.delete(0, "end")
        self.titulo.config(text="Escolha uma música")
        self.atualizar_lista()

    # ---------- tocar
    def botao_tocar(self):
        """Pelo botao da janela: conta 3s pra dar tempo de clicar no jogo / dar play na musica."""
        if self.motor.tocando.is_set():
            self.motor.pausar()
            return
        if self.contagem_id:
            self._cancelar_contagem()
            self.status("Contagem cancelada.")
            return
        if not self.atual:
            self.status("Escolha uma música primeiro.", erro=True)
            return
        self._contar(3)

    def _contar(self, n):
        if n == 0:
            self.contagem_id = None
            self.motor.tocar()
            return
        dica = "dá play na música quando chegar no 0!" if self._usa_ritmo() else "clica no jogo!"
        self.status(f"Começando em {n}... {dica}")
        self.bt_tocar.config(text=f"⏱ {n}  (cancelar)")
        self.contagem_id = self.root.after(1000, self._contar, n - 1)

    def _cancelar_contagem(self):
        if self.contagem_id:
            self.root.after_cancel(self.contagem_id)
            self.contagem_id = None
            self.bt_tocar.config(text="▶ Tocar (F8)")

    def alternar(self):
        """Pelo F8: comeca na hora (bom pra apertar junto com o play da musica)."""
        self._cancelar_contagem()
        if self.motor.tocando.is_set():
            self.motor.pausar()
        elif self.atual:
            self.motor.tocar()

    def proxima(self):
        nomes = list(self.musicas)
        if not nomes:
            return
        i = (nomes.index(self.atual) + 1) % len(nomes) if self.atual in nomes else 0
        self.atualizar_lista(selecionar=nomes[i])

    # ---------- chat
    def gravar_chat(self):
        x, y = rato.position
        self.cfg["posicao_clique"] = [int(x), int(y)]
        self.cfg["abrir_chat"] = "clique"
        salvar_config(self.cfg)
        self._mostrar_chat()
        self.status("Posição do chat gravada!")

    def _mostrar_chat(self):
        p = self.cfg["posicao_clique"]
        if self.cfg["abrir_chat"] == "clique" and p:
            self.lb_chat.config(text=f"Caixa do chat: ({p[0]}, {p[1]})  ·  pra mudar, aponte o mouse "
                                     "na caixa de texto do chat e aperte F7", foreground="")
        else:
            self.lb_chat.config(text="⚠ Caixa do chat não gravada: abra o chat no jogo, aponte o mouse "
                                     "em \"Para escrever a mensagem...\" e aperte F7",
                                foreground="#c0392b")

    # ---------- teclas globais e eventos
    def _tecla_global(self, tecla):
        acoes = {keyboard.Key.f7: "f7", keyboard.Key.f8: "f8",
                 keyboard.Key.f9: "f9", keyboard.Key.f10: "f10"}
        if tecla in acoes:
            self.eventos.put(("tecla", acoes[tecla]))

    def _processar_eventos(self):
        try:
            while True:
                tipo, valor = self.eventos.get_nowait()
                if tipo == "tecla":
                    {"f7": self.gravar_chat, "f8": self.alternar,
                     "f9": lambda: (self._cancelar_contagem(), self.motor.parar()),
                     "f10": self.proxima}[valor]()
                elif tipo == "linha":
                    self.letra.selection_clear(0, "end")
                    if valor >= 0:
                        self.letra.selection_set(valor)
                        self.letra.see(valor)
                elif tipo == "estado":
                    self._cancelar_contagem()
                    tocando = valor == "tocando"
                    self.bt_tocar.config(text="⏸ Pausar (F8)" if tocando else "▶ Tocar (F8)")
                    if valor != "pronto":
                        self.status({"tocando": "Tocando...", "pausado": "Pausado.",
                                     "parado": "Parado.", "fim": "Fim da música!"}[valor])
                elif tipo == "erro":
                    self.status(valor, erro=True)
        except queue.Empty:
            pass
        self.root.after(100, self._processar_eventos)

    def status(self, texto, erro=False):
        self.lb_status.config(text=texto, foreground="#c0392b" if erro else "#555")

    # ---------- janelas auxiliares
    def janela_buscar(self):
        JanelaBuscar(self)

    def janela_colar(self):
        JanelaColar(self)


class JanelaBuscar:
    def __init__(self, app):
        self.app = app
        self.resultados = []
        w = self.w = tk.Toplevel(app.root)
        w.title("Buscar letra")
        w.geometry("640x420")
        w.transient(app.root)
        w.grab_set()

        topo = ttk.Frame(w, padding=10)
        topo.pack(fill="x")
        ttk.Label(topo, text="Música ou artista:").pack(side="left")
        self.termo = ttk.Entry(topo, font=("Segoe UI", 10))
        self.termo.pack(side="left", fill="x", expand=True, padx=6)
        self.termo.bind("<Return>", lambda e: self.buscar())
        self.termo.focus()
        ttk.Button(topo, text="Buscar", command=self.buscar).pack(side="left")

        colunas = ("artista", "musica", "duracao", "ritmo")
        self.tabela = ttk.Treeview(w, columns=colunas, show="headings", selectmode="browse")
        for c, titulo, larg in zip(colunas, ("Artista", "Música", "Duração", "Ritmo"),
                                   (190, 260, 70, 60)):
            self.tabela.heading(c, text=titulo)
            self.tabela.column(c, width=larg, anchor="center" if c in ("duracao", "ritmo") else "w")
        self.tabela.pack(fill="both", expand=True, padx=10)
        self.tabela.bind("<Double-Button-1>", lambda e: self.salvar())

        base = ttk.Frame(w, padding=10)
        base.pack(fill="x")
        self.info = ttk.Label(base, text="♪ = tem o tempo de cada linha (dá pra usar o ritmo da música)",
                              foreground="#777")
        self.info.pack(side="left")
        ttk.Button(base, text="Salvar música", command=self.salvar).pack(side="right")

    def buscar(self):
        termo = self.termo.get().strip()
        if not termo:
            return
        self.info.config(text="Buscando...", foreground="#777")
        self.tabela.delete(*self.tabela.get_children())

        def trabalho():
            try:
                res = buscar_letras(termo)
                self.w.after(0, self._mostrar, res, None)
            except Exception as e:  # noqa: BLE001
                self.w.after(0, self._mostrar, [], e)

        threading.Thread(target=trabalho, daemon=True).start()

    def _mostrar(self, res, erro):
        if erro:
            self.info.config(text=f"Erro na busca: {erro}", foreground="#c0392b")
            return
        # musicas com ritmo primeiro
        self.resultados = sorted(res, key=lambda d: not d.get("syncedLyrics"))
        for i, d in enumerate(self.resultados):
            dur = int(d.get("duration") or 0)
            self.tabela.insert("", "end", iid=str(i), values=(
                d.get("artistName", ""), d.get("trackName", ""),
                f"{dur // 60}:{dur % 60:02d}", "♪" if d.get("syncedLyrics") else ""))
        if self.resultados:
            self.tabela.selection_set("0")
            self.info.config(text=f"{len(self.resultados)} resultados. Dois cliques pra salvar.",
                             foreground="#777")
        else:
            self.info.config(text="Nada encontrado. Tenta com o nome do artista junto.",
                             foreground="#c0392b")

    def salvar(self):
        sel = self.tabela.selection()
        if not sel:
            return
        d = self.resultados[int(sel[0])]
        nome = nome_seguro(f"{d.get('trackName', '')} - {d.get('artistName', '')}")
        if d.get("syncedLyrics"):
            conteudo, ext = d["syncedLyrics"], ".lrc"
        else:
            conteudo, ext = limpar_letra(d["plainLyrics"]), ".txt"
        with open(os.path.join(PASTA_LETRAS, nome + ext), "w", encoding="utf-8") as f:
            f.write(conteudo.strip() + "\n")
        self.w.destroy()
        self.app.atualizar_lista(selecionar=nome)
        self.app.status(f"\"{nome}\" salva!")


class JanelaColar:
    """Pra letras que a busca nao acha: cola o texto copiado de um site."""

    def __init__(self, app):
        self.app = app
        w = self.w = tk.Toplevel(app.root)
        w.title("Colar letra")
        w.geometry("520x480")
        w.transient(app.root)
        w.grab_set()

        topo = ttk.Frame(w, padding=10)
        topo.pack(fill="x")
        ttk.Label(topo, text="Nome:").pack(side="left")
        self.nome = ttk.Entry(topo, font=("Segoe UI", 10))
        self.nome.pack(side="left", fill="x", expand=True, padx=6)
        self.nome.focus()

        ttk.Label(w, text="Letra (já colei o que estava copiado; pode editar):",
                  padding=(10, 0)).pack(anchor="w")
        self.texto = tk.Text(w, font=("Segoe UI", 10), wrap="word")
        self.texto.pack(fill="both", expand=True, padx=10, pady=6)
        try:
            self.texto.insert("1.0", limpar_letra(pyperclip.paste() or ""))
        except Exception:  # noqa: BLE001
            pass

        ttk.Button(w, text="Salvar", command=self.salvar).pack(anchor="e", padx=10, pady=(0, 10))

    def salvar(self):
        nome = nome_seguro(self.nome.get())
        letra = limpar_letra(self.texto.get("1.0", "end"))
        if not nome or not letra:
            messagebox.showwarning("Colar letra", "Coloca o nome e a letra.", parent=self.w)
            return
        with open(os.path.join(PASTA_LETRAS, nome + ".txt"), "w", encoding="utf-8") as f:
            f.write(letra + "\n")
        self.w.destroy()
        self.app.atualizar_lista(selecionar=nome)
        self.app.status(f"\"{nome}\" salva!")


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
