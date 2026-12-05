import { Quote, X } from "lucide-react";
import type { TextQuote } from "./quoteDraft";
import "./textQuotes.css";

export function QuoteShelf({ quotes, onRemove, disabled }: {
  quotes: readonly TextQuote[]; onRemove: (id: string) => void; disabled: boolean;
}) {
  if (!quotes.length) return null;
  return <div className="text-quotes-shelf" role="region" aria-label="待发送的引用">
    {quotes.map((quote, index) => <div className="text-quotes-card" key={quote.id}>
      <details>
        <summary><Quote size={14} aria-hidden="true" /><span className="text-quotes-number">引用 {index + 1}</span>
          <span className="text-quotes-preview">{quote.text}</span></summary>
        <blockquote>{quote.text}</blockquote>
      </details>
      {quote.comment && <p className="text-quotes-comment">{quote.comment}</p>}
      <button type="button" className="text-quotes-remove" aria-label={`移除引用 ${index + 1}`}
        disabled={disabled} onClick={() => onRemove(quote.id)}><X size={14} aria-hidden="true" /></button>
    </div>)}
  </div>;
}
