import { useState, useEffect, useRef, useCallback } from "react";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Card } from "../components/ui/card";
import { ScrollArea } from "../components/ui/scroll-area";
import {
  Send,
  ChefHat,
  Plus,
  MessageCircle,
  Clock,
  Mic,
  MicOff,
  PanelLeft,
  HelpCircle,
  X,
  Lightbulb,
  MessageSquare,
  Volume2,
} from "lucide-react";
import { Link } from "react-router-dom";
import {
  api,
  errorMessage,
  getSessionId,
  setSessionId,
  type ChatDto,
  type ConversationDto,
  type MessageDto,
} from "../lib/api";
import { textDirection } from "../lib/utils";

const MAX_MESSAGE_LENGTH = 1000; // même limite que le backend

interface Message {
  id: number;
  text: string;
  isUser: boolean;
  timestamp: Date;
}

interface Conversation {
  id: string;
  title: string;
  lastMessage: string;
  timestamp: Date;
  status?: string;
}

const toConversation = (c: ConversationDto): Conversation => ({
  id: c.session_id,
  title: c.title || "Nouvelle commande",
  lastMessage: c.last_message || "",
  timestamp: new Date(c.created_at),
  status: c.status,
});

const toMessage = (m: MessageDto): Message => ({
  id: m.id,
  text: m.text,
  isUser: m.is_user,
  timestamp: new Date(m.timestamp),
});

const microphoneError = (error: unknown) => {
  switch (error instanceof DOMException ? error.name : "") {
    case "NotAllowedError":
      return "Permission microphone refusée. Activez-la dans les paramètres de votre appareil.";
    case "NotFoundError":
      return "Aucun microphone trouvé sur cet appareil.";
    case "NotReadableError":
    case "AbortError":
      return "Le microphone est peut-être déjà utilisé par une autre application.";
    case "SecurityError":
      return "L'accès au microphone nécessite une connexion sécurisée.";
    default:
      return "Impossible d'accéder au microphone.";
  }
};

const Client = () => {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [currentConvId, setCurrentConvId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [inputMessage, setInputMessage] = useState("");
  const [isSending, setIsSending] = useState(false);
  const [error, setError] = useState("");
  const [isRecording, setIsRecording] = useState(false);
  // Sur mobile, la barre latérale masquerait le chat.
  const [isSidebarOpen, setIsSidebarOpen] = useState(() => window.innerWidth >= 768);
  const [isHelpOpen, setIsHelpOpen] = useState(false);
  const chatEndRef = useRef<HTMLDivElement | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  // Conversation affichée : permet d'ignorer les réponses arrivées après un changement.
  const activeConvRef = useRef<string | null>(null);

  const refreshConversations = useCallback(async () => {
    const convs = (await api<ConversationDto[]>("/conversations")).map(toConversation);
    setConversations(convs);
    return convs;
  }, []);

  const openConversation = useCallback(async (convId: string) => {
    activeConvRef.current = convId;
    setSessionId(convId);
    setCurrentConvId(convId);
    setMessages([]);
    setInputMessage("");
    setError("");
    try {
      const msgs = await api<MessageDto[]>(`/messages/${convId}`);
      if (activeConvRef.current === convId) setMessages(msgs.map(toMessage));
    } catch (err) {
      if (activeConvRef.current === convId) setError(errorMessage(err));
    }
  }, []);

  useEffect(() => {
    refreshConversations()
      .then((convs) => {
        if (convs.length === 0 || activeConvRef.current !== null) return;
        const saved = convs.find((c) => c.id === getSessionId());
        openConversation((saved ?? convs[0]).id);
      })
      .catch((err) => setError(errorMessage(err)));
  }, [refreshConversations, openConversation]);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, isSending]);

  // Libère le microphone si l'on quitte la page pendant un enregistrement.
  useEffect(
    () => () => {
      const recorder = recorderRef.current;
      if (recorder) {
        recorder.onstop = null;
        recorder.stream.getTracks().forEach((track) => track.stop());
      }
    },
    [],
  );

  const handleSelectConversation = (convId: string) => {
    openConversation(convId);
  };

  const handleNewConversation = async () => {
    try {
      const conv = await api<ConversationDto>("/conversations", {
        method: "POST",
        body: { title: "Nouvelle commande" },
      });
      setConversations((prev) => [toConversation(conv), ...prev]);
      await openConversation(conv.session_id);
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  const handleSendMessage = async () => {
    const text = inputMessage.trim();
    const convId = currentConvId;
    if (!text || convId === null || isSending || isInputDisabled) return;

    const pending: Message = { id: -Date.now(), text, isUser: true, timestamp: new Date() };
    setMessages((prev) => [...prev, pending]);
    setInputMessage("");
    setError("");
    setIsSending(true);

    try {
      const { response } = await api<ChatDto>("/chat-rag", {
        method: "POST",
        body: { message: text, session_id: convId },
      });
      if (activeConvRef.current === convId) {
        setMessages((prev) => [
          ...prev,
          { id: pending.id - 1, text: response, isUser: false, timestamp: new Date() },
        ]);
      }
      // Titre, dernier message et statut viennent du serveur.
      refreshConversations().catch(() => undefined);
    } catch (err) {
      // Rien n'a été enregistré : on rend le texte à l'utilisateur pour qu'il réessaie.
      if (activeConvRef.current === convId) {
        setMessages((prev) => prev.filter((m) => m.id !== pending.id));
        setInputMessage(text);
        setError(errorMessage(err));
      }
    } finally {
      setIsSending(false);
    }
  };

  const toggleRecording = async () => {
    if (isRecording) {
      recorderRef.current?.stop();
      setIsRecording(false);
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia) {
      setError("Votre appareil ou navigateur ne permet pas l'accès au microphone.");
      return;
    }
    setError("");

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const recorder = new MediaRecorder(stream);
      const chunks: Blob[] = [];
      recorder.ondataavailable = (e) => chunks.push(e.data);
      recorder.onstop = async () => {
        stream.getTracks().forEach((track) => track.stop());
        const formData = new FormData();
        formData.append("file", new Blob(chunks, { type: recorder.mimeType || "audio/webm" }), "audio");
        try {
          const { text } = await api<{ text: string }>("/transcribe", {
            method: "POST",
            body: formData,
          });
          if (text) setInputMessage(text);
        } catch (err) {
          setError(errorMessage(err));
        }
      };
      recorder.start();
      recorderRef.current = recorder;
      setIsRecording(true);
    } catch (err) {
      setError(microphoneError(err));
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Enter" && !e.nativeEvent.isComposing) handleSendMessage();
  };

  const formatTime = (date: Date) => {
    const now = new Date();
    const diff = now.getTime() - date.getTime();
    const minutes = Math.floor(diff / 60000);
    const hours = Math.floor(diff / 3600000);
    const days = Math.floor(diff / 86400000);
    return minutes < 60 ? `${minutes}m` : hours < 24 ? `${hours}h` : `${days}j`;
  };

  const toggleSidebar = () => {
    setIsSidebarOpen(!isSidebarOpen);
  };

  const currentConversation = conversations.find((c) => c.id === currentConvId);
  const isCommandeConfirmee = currentConversation?.status === "terminee";
  const isInputDisabled = currentConvId === null || isCommandeConfirmee;

  return (
    <div className="h-screen bg-background flex">
      {/* Sidebar */}
      <div
        className={`${
          isSidebarOpen ? "w-80" : "w-0"
        } bg-card border-r border-border flex flex-col h-full transition-all duration-300 ease-in-out overflow-hidden`}
      >
        <div className="p-4 border-b border-border">
          <Button
            onClick={handleNewConversation}
            className="w-full justify-start gap-2 bg-snack-red hover:bg-snack-red/90 text-white"
          >
            <Plus className="w-4 h-4" />
            Nouvelle commande
          </Button>
        </div>
        <ScrollArea className="flex-1 h-0">
          <div className="p-2 space-y-1">
            {[...conversations]
              .sort((a, b) => b.timestamp.getTime() - a.timestamp.getTime())
              .map((conv) => (
                <Button
                  key={conv.id}
                  variant="ghost"
                  className="w-full justify-start h-auto p-3 hover:bg-accent/50"
                  onClick={() => handleSelectConversation(conv.id)}
                >
                  <div className="flex items-start gap-3 w-full">
                    <MessageCircle className="w-4 h-4 mt-1 text-muted-foreground" />
                    <div className="flex-1 text-left overflow-hidden">
                      <div dir={textDirection(conv.title)} className="font-medium text-sm truncate">
                        {conv.title}
                      </div>
                      <div className="text-xs text-muted-foreground truncate mt-1">
                        {conv.lastMessage}
                      </div>
                    </div>
                    <div className="text-xs text-muted-foreground">
                      <Clock className="w-3 h-3" />
                      {formatTime(conv.timestamp)}
                    </div>
                  </div>
                </Button>
              ))}
          </div>
        </ScrollArea>
        <div className="p-4 border-t border-border">
          <Link to="/dashboard" className="text-sm text-muted-foreground hover:text-snack-orange">
            ← Changer de mode
          </Link>
        </div>
      </div>

      {/* Chat Area */}
      <div className="flex-1 flex flex-col h-full">
        <header className="bg-card border-b border-border p-4">
          <div className="flex items-center gap-3">
            <Button
              variant="ghost"
              size="icon"
              onClick={toggleSidebar}
              className="h-8 w-8 hover:bg-accent/50"
            >
              <PanelLeft className="w-4 h-4" />
            </Button>
            <div className="bg-gradient-to-r from-snack-red to-snack-orange p-2 rounded-full">
              <ChefHat className="w-5 h-5 text-white" />
            </div>
            <div className="flex-1">
              <h1 className="font-semibold text-foreground">Assistant SnackZinabi</h1>
              <p className="text-sm text-muted-foreground">Votre assistant culinaire personnel</p>
            </div>
            <Button
              variant="ghost"
              size="icon"
              onClick={() => setIsHelpOpen(!isHelpOpen)}
              className="h-8 w-8 hover:bg-accent/50"
            >
              <HelpCircle className="w-4 h-4" />
            </Button>
          </div>
        </header>

        <ScrollArea className="flex-1 h-0">
          <div className="p-6 max-w-3xl mx-auto space-y-6">
            {messages.map((message) => (
              <div
                key={message.id}
                className={`flex ${message.isUser ? "justify-end" : "justify-start"}`}
              >
                <div className="flex items-start gap-3 max-w-[80%]">
                  {!message.isUser && (
                    <div className="bg-gradient-to-r from-snack-red to-snack-orange p-2 rounded-full">
                      <ChefHat className="w-4 h-4 text-white" />
                    </div>
                  )}
                  <div
                    className={`rounded-2xl px-4 py-3 ${
                      message.isUser ? "bg-snack-red text-white" : "bg-muted text-foreground"
                    }`}
                  >
                    {/* Un sens par ligne : le message d'accueil mélange les langues. */}
                    <div className="text-sm break-words">
                      {message.text.split("\n").map((line, i) => (
                        <p key={i} dir={textDirection(line)} className="min-h-[1.25rem] text-start">
                          {line}
                        </p>
                      ))}
                    </div>
                    <p className="text-xs mt-2">
                      {message.timestamp.toLocaleTimeString([], {
                        hour: "2-digit",
                        minute: "2-digit",
                      })}
                    </p>
                  </div>
                  {message.isUser && (
                    <div className="w-8 h-8 bg-snack-orange rounded-full flex items-center justify-center">
                      <span className="text-white text-sm font-medium">U</span>
                    </div>
                  )}
                </div>
              </div>
            ))}
            {isSending && (
              <p className="text-sm text-muted-foreground" role="status">
                L'assistant écrit…
              </p>
            )}
            <div ref={chatEndRef} />
          </div>
        </ScrollArea>

        <div className="border-t border-border p-4">
          <div className="max-w-3xl mx-auto">
            {error && (
              <p role="alert" className="mb-2 text-sm text-red-600">
                {error}
              </p>
            )}
            <Card className="p-4">
              <div className="flex items-end gap-3">
                <Input
                  value={inputMessage}
                  onChange={(e) => setInputMessage(e.target.value)}
                  onKeyDown={handleKeyDown}
                  maxLength={MAX_MESSAGE_LENGTH}
                  aria-label="Votre message"
                  dir={textDirection(inputMessage)}
                  placeholder={
                    currentConvId === null
                      ? "Cliquez sur « Nouvelle commande » pour commencer"
                      : isCommandeConfirmee
                        ? "Commande confirmée"
                        : "Tapez votre message..."
                  }
                  className="flex-1 border-0 shadow-none focus-visible:ring-0 text-base"
                  disabled={isInputDisabled}
                />
                <Button
                  variant="ghost"
                  size="icon"
                  onClick={toggleRecording}
                  className={`h-11 w-11 ${
                    isRecording ? "bg-red-100 text-red-600 hover:bg-red-200" : "hover:bg-accent"
                  }`}
                  disabled={isInputDisabled}
                  aria-label={isRecording ? "Arrêter l'enregistrement" : "Enregistrer un message vocal"}
                >
                  {isRecording ? <MicOff className="w-5 h-5" /> : <Mic className="w-5 h-5" />}
                </Button>
                <Button
                  onClick={handleSendMessage}
                  disabled={!inputMessage.trim() || isInputDisabled || isSending}
                  aria-label="Envoyer"
                  className="h-11 px-4 bg-snack-red hover:bg-snack-red/90 text-white disabled:opacity-50"
                >
                  <Send className="w-4 h-4" />
                </Button>
              </div>
            </Card>
          </div>
        </div>
      </div>

      {/* Help Sidebar on the right */}
      <div
        className={`${
          isHelpOpen ? "w-80" : "w-0"
        } bg-card border-l border-border flex flex-col h-full transition-all duration-300 ease-in-out overflow-hidden animate-slide-in-right`}
      >
        <div className="p-4 border-b border-border flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Lightbulb className="w-5 h-5 text-snack-orange" />
            <h3 className="font-semibold text-foreground">Guide d'utilisation</h3>
          </div>
          <Button
            variant="ghost"
            size="icon"
            onClick={() => setIsHelpOpen(false)}
            className="h-6 w-6 hover:bg-accent/50"
          >
            <X className="w-4 h-4" />
          </Button>
        </div>

        <ScrollArea className="flex-1 h-0">
          <div className="p-4 space-y-6">
            <div className="space-y-3">
              <div className="flex items-center gap-2">
                <MessageSquare className="w-4 h-4 text-snack-red" />
                <h4 className="font-medium text-foreground">Comment commander ?</h4>
              </div>
              <div className="space-y-2 text-sm text-muted-foreground">
                <p>• Décrivez simplement ce que vous voulez</p>
                <p>• Exemple : "Je voudrais un sandwich au poulet"</p>
                <p>• Example: "Two large chicken tacos"</p>
                <p dir="rtl">• مثال: "بغيت جوج طاكوس بالدجاج"</p>
                <p>• L'assistant vous guidera étape par étape</p>
              </div>
            </div>

            <div className="space-y-3">
              <div className="flex items-center gap-2">
                <Volume2 className="w-4 h-4 text-snack-orange" />
                <h4 className="font-medium text-foreground">Commande vocale</h4>
              </div>
              <div className="space-y-2 text-sm text-muted-foreground">
                <p>• Appuyez sur le micro pour enregistrer votre voix</p>
                <p>• Parlez clairement votre commande</p>
                <p>• Appuyez à nouveau pour transcrire, puis envoyez</p>
              </div>
            </div>
          </div>
        </ScrollArea>
      </div>
    </div>
  );
};

export default Client;