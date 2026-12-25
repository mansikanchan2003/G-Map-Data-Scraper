/** A Material Symbols icon, hidden from screen readers (the button or text beside it carries the meaning). */
export const Icon = ({ name, className = '' }: { name: string; className?: string }) =>
  <span className={`material-symbols-outlined ${className}`} aria-hidden="true">{name}</span>;
