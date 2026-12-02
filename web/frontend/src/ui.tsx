import { CircleAlert, Database, Plus } from 'lucide-react';

export function Alert({ message }: { message: string }) {
  return <div className="alert" role="alert"><CircleAlert size={18} aria-hidden="true" />{message}</div>;
}

export function IndexEmpty({ children }: { children: string }) {
  return (
    <div className="empty-card surface">
      <div className="empty-icon"><Database size={24} aria-hidden="true" /></div>
      <h2>Create an index first</h2>
      <p>{children}</p>
      <a className="button button-primary" href="#create"><Plus size={17} aria-hidden="true" />Create index</a>
    </div>
  );
}
