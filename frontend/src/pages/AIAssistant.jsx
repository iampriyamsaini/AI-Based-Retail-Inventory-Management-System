import React, { useState, useRef, useEffect } from 'react';
import { useApp } from '../context/AppContext';
import { assistantService } from '../services/api';
import { BotMessageSquare, Send, Sparkles, User, RefreshCw, Package, TrendingUp, AlertTriangle, Truck, Calendar, ChevronRight } from 'lucide-react';

export const AIAssistant = () => {
  const { settings } = useApp();

  const INITIAL_MESSAGE = {
    id: 'welcome',
    role: 'assistant',
    text: `👋 **Welcome to Stockify AI Assistant!**\n\nI have live access to your ${settings.store.name} inventory data. I can answer questions about stock levels, demand forecasts, expiry risks, revenue, and supplier performance.\n\nAsk me anything, or choose a quick question below to get started!`,
    type: 'info',
    suggestions: ['Which products are running low?', 'What are my top-selling products?', 'Which items are near expiry?', 'What is my revenue today?'],
    timestamp: new Date().toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' })
  };

  const [messages, setMessages] = useState([INITIAL_MESSAGE]);
  const [inputText, setInputText] = useState('');
  const [isTyping, setIsTyping] = useState(false);
  const messagesEndRef = useRef(null);
  const inputRef = useRef(null);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, isTyping]);

  const handleSend = async (text = inputText.trim()) => {
    if (!text) return;

    const userMsg = {
      id: `user-${Date.now()}`,
      role: 'user',
      text,
      timestamp: new Date().toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' })
    };

    setMessages(prev => [...prev, userMsg]);
    setInputText('');
    setIsTyping(true);

    let response;

    try {
      const apiResponse = await assistantService.ask(text);
      response = apiResponse.data;
    } catch (error) {
      response = {
        text: '⚠️ I could not reach the business data service right now. Please try again in a moment.',
        type: 'warning',
        suggestions: ['What are my top-selling products?', 'Which products are low in stock?']
      };
    }

    const assistantMsg = {
      id: `ai-${Date.now()}`,
      role: 'assistant',
      text: response.text,
      type: response.type,
      suggestions: response.suggestions,
      timestamp: new Date().toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' })
    };

    setIsTyping(false);
    setMessages(prev => [...prev, assistantMsg]);
  };

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  const handleReset = () => {
    setMessages([INITIAL_MESSAGE]);
    setInputText('');
    setIsTyping(false);
    inputRef.current?.focus();
  };

  // Simple markdown-like text renderer
  const renderText = (text) => {
    const lines = text.split('\n');
    return lines.map((line, idx) => {
      // Bold **text**
      const parts = line.split(/\*\*(.*?)\*\*/g);
      const rendered = parts.map((part, i) =>
        i % 2 === 1 ? <strong key={i} className="font-bold">{part}</strong> : part
      );
      return (
        <span key={idx} className="block leading-relaxed">
          {rendered}
        </span>
      );
    });
  };

  const QUICK_PROMPTS = [
    { icon: Package, text: 'Which products are running low?' },
    { icon: TrendingUp, text: 'What are my top-selling products?' },
    { icon: AlertTriangle, text: 'Which items are near expiry?' },
    { icon: Truck, text: 'Show me my supplier info' },
    { icon: Calendar, text: 'What is my total revenue?' },
    { icon: Sparkles, text: 'Show me the demand forecast' }
  ];

  return (
    <div className="flex flex-col h-[calc(100vh-9rem)] max-h-[820px]">
      {/* Header */}
      <div className="flex items-center justify-between pb-4 border-b border-slate-200 dark:border-slate-800 mb-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-gradient-to-tr from-blue-600 to-indigo-600 text-white flex items-center justify-center shadow-md shadow-blue-500/20">
            <BotMessageSquare className="w-5 h-5" />
          </div>
          <div>
            <h2 className="text-base font-bold text-slate-900 dark:text-white flex items-center gap-2">
              Stockify AI Assistant
              <span className="text-[9px] font-bold px-1.5 py-0.5 rounded-full bg-emerald-100 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-400 uppercase tracking-wide flex items-center gap-0.5">
                <Sparkles className="w-2.5 h-2.5" /> Data-Driven
              </span>
            </h2>
            <p className="text-xs text-slate-400">Live inventory data • Answers computed from your recorded business data</p>
          </div>
        </div>
        <button
          onClick={handleReset}
          className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 rounded-xl transition-colors"
          title="Reset conversation"
        >
          <RefreshCw className="w-3.5 h-3.5" />
          Reset Chat
        </button>
      </div>

      {/* Chat Messages */}
      <div className="flex-1 overflow-y-auto space-y-4 pr-1 pb-2">
        {messages.map((msg) => (
          <div
            key={msg.id}
            className={`flex gap-3 ${msg.role === 'user' ? 'flex-row-reverse' : 'flex-row'}`}
          >
            {/* Avatar */}
            {msg.role === 'assistant' ? (
              <div className="w-8 h-8 rounded-xl bg-gradient-to-tr from-blue-600 to-indigo-600 text-white flex items-center justify-center shadow-sm shrink-0 mt-0.5">
                <BotMessageSquare className="w-4 h-4" />
              </div>
            ) : (
              <div className="w-8 h-8 rounded-xl bg-slate-200 dark:bg-slate-700 text-slate-600 dark:text-slate-300 flex items-center justify-center shrink-0 mt-0.5">
                <User className="w-4 h-4" />
              </div>
            )}

            {/* Bubble */}
            <div className={`flex flex-col max-w-[80%] ${msg.role === 'user' ? 'items-end' : 'items-start'}`}>
              <div
                className={`px-4 py-3 rounded-2xl text-xs leading-relaxed ${
                  msg.role === 'user'
                    ? 'bg-blue-600 text-white rounded-tr-sm'
                    : 'bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 text-slate-800 dark:text-slate-200 shadow-soft rounded-tl-sm'
                }`}
              >
                {renderText(msg.text)}
              </div>

              <span className="text-[9px] text-slate-400 mt-1 px-1">{msg.timestamp}</span>

              {/* Suggestion Pills (only for assistant messages) */}
              {msg.role === 'assistant' && msg.suggestions && msg.suggestions.length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {msg.suggestions.map((s, idx) => (
                    <button
                      key={idx}
                      onClick={() => handleSend(s)}
                      className="inline-flex items-center gap-1 px-2.5 py-1 text-[11px] font-semibold text-blue-700 dark:text-blue-300 bg-blue-50 dark:bg-blue-950/60 hover:bg-blue-100 dark:hover:bg-blue-900 border border-blue-200 dark:border-blue-800 rounded-full transition-colors"
                    >
                      {s}
                      <ChevronRight className="w-3 h-3" />
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        ))}

        {/* Typing Indicator */}
        {isTyping && (
          <div className="flex gap-3">
            <div className="w-8 h-8 rounded-xl bg-gradient-to-tr from-blue-600 to-indigo-600 text-white flex items-center justify-center shrink-0">
              <BotMessageSquare className="w-4 h-4" />
            </div>
            <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-soft rounded-2xl rounded-tl-sm px-4 py-3">
              <div className="flex items-center gap-1.5">
                <div className="w-1.5 h-1.5 rounded-full bg-blue-500 animate-bounce [animation-delay:-0.3s]"></div>
                <div className="w-1.5 h-1.5 rounded-full bg-blue-500 animate-bounce [animation-delay:-0.15s]"></div>
                <div className="w-1.5 h-1.5 rounded-full bg-blue-500 animate-bounce"></div>
                <span className="text-[11px] text-slate-400 ml-1">Stockify AI is analyzing your inventory...</span>
              </div>
            </div>
          </div>
        )}

        <div ref={messagesEndRef} />
      </div>

      {/* Quick Prompt Pills */}
      {messages.length <= 2 && (
        <div className="py-3 border-t border-slate-100 dark:border-slate-800">
          <p className="text-[11px] font-bold text-slate-400 uppercase tracking-wide mb-2 px-1">Quick Questions</p>
          <div className="grid grid-cols-2 md:grid-cols-3 gap-2">
            {QUICK_PROMPTS.map((qp, idx) => (
              <button
                key={idx}
                onClick={() => handleSend(qp.text)}
                className="flex items-center gap-2 px-3 py-2 text-xs font-medium text-slate-700 dark:text-slate-300 bg-slate-50 dark:bg-slate-800/60 hover:bg-slate-100 dark:hover:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl transition-colors text-left"
              >
                <qp.icon className="w-3.5 h-3.5 text-blue-500 shrink-0" />
                <span className="truncate">{qp.text}</span>
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Input Bar */}
      <div className="pt-3 border-t border-slate-200 dark:border-slate-800">
        <div className="flex items-end gap-2 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-2 shadow-soft focus-within:border-blue-500 transition-colors">
          <textarea
            ref={inputRef}
            value={inputText}
            onChange={(e) => setInputText(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="Ask about stock levels, demand forecasts, revenue, expiry alerts..."
            rows={1}
            className="flex-1 resize-none bg-transparent text-xs text-slate-900 dark:text-white placeholder-slate-400 focus:outline-none py-1.5 px-2 max-h-24"
            style={{ overflow: 'hidden' }}
            onInput={(e) => {
              e.target.style.height = 'auto';
              e.target.style.height = Math.min(e.target.scrollHeight, 96) + 'px';
            }}
          />
          <button
            onClick={() => handleSend()}
            disabled={!inputText.trim() || isTyping}
            className="shrink-0 w-9 h-9 bg-blue-600 hover:bg-blue-700 disabled:opacity-40 disabled:cursor-not-allowed text-white rounded-xl flex items-center justify-center transition-colors shadow-sm"
          >
            <Send className="w-4 h-4" />
          </button>
        </div>
        <p className="text-[10px] text-slate-400 mt-1.5 px-1 text-center">
          Answers are computed from your recorded business data. No external AI provider is configured.
        </p>
      </div>
    </div>
  );
};
