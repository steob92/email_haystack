import { useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { Check, ChevronDown, CircleCheck, ListChecks, Plus, SlidersHorizontal, Trash2, X } from 'lucide-react';
import { createIndex, messageFrom } from './api';
import type { EntryIdField, Index, QuestionKind } from './api';
import { Alert } from './ui';

interface DraftQuestion {
  key: number;
  id: string;
  text: string;
  kind: QuestionKind;
  answers: string[];
}

const questionTypes = [
  { kind: 'noul', label: 'Yes / No', description: 'A true or false answer.', Icon: Check },
  { kind: 'score', label: 'Score', description: 'An ordered scale with named levels.', Icon: SlidersHorizontal },
  { kind: 'choice', label: 'Choice', description: 'One answer from a list of options.', Icon: ListChecks },
] as const;

const emptyQuestion = (key: number): DraftQuestion => ({ key, id: '', text: '', kind: 'noul', answers: [] });

export function CreateIndex({ onCreated }: { onCreated: (index: Index) => void }) {
  const [name, setName] = useState('');
  const [idField, setIdField] = useState<EntryIdField | ''>('');
  const [questions, setQuestions] = useState<DraftQuestion[]>([emptyQuestion(1)]);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [requestError, setRequestError] = useState('');
  const [saving, setSaving] = useState(false);
  const [created, setCreated] = useState('');
  const nextKey = useRef(2);

  function updateQuestion(key: number, updates: Partial<DraftQuestion>) {
    setQuestions((current) => current.map((question) => question.key === key ? { ...question, ...updates } : question));
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const cleanName = name.trim();
    const issues: Record<string, string> = {};
    const questionNames = new Set<string>();
    if (!cleanName) issues.name = 'Enter an index name.';
    for (const question of questions) {
      const nameField = `question-name-${question.key}`;
      const questionName = question.id.trim();
      if (!questionName) {
        issues[nameField] = 'Enter a question name.';
      } else if (!/^[a-z][a-z0-9_]*$/i.test(questionName)) {
        issues[nameField] = 'Start with a letter and use only letters, numbers, and underscores.';
      } else if (questionNames.has(questionName)) {
        issues[nameField] = 'Use a different name for each question.';
      }
      questionNames.add(questionName);
      if (!question.text.trim()) issues[`prompt-${question.key}`] = 'Enter a question.';
      if (question.kind === 'noul') continue;
      const answers = question.answers.map((value) => value.trim());
      const label = question.kind === 'score' ? 'level' : 'option';
      if (answers.length === 0 || answers.some((answer) => !answer)) {
        issues[`answers-${question.key}`] = `Enter a label for each ${label}.`;
      } else if (new Set(answers.map((answer) => answer.toLowerCase())).size !== answers.length) {
        issues[`answers-${question.key}`] = `Use a different label for each ${label}.`;
      }
    }
    setErrors(issues);
    setRequestError('');
    if (Object.keys(issues).length) {
      document.getElementById(Object.keys(issues)[0])?.focus();
      return;
    }

    setSaving(true);
    try {
      const index = await createIndex(cleanName, {
        class_name: 'EmailQuestionnaire',
        id_field: idField || null,
        questions: questions.map((question) => ({
          id: question.id.trim(),
          text: question.text.trim(),
          kind: question.kind,
          choices: question.kind === 'choice' ? question.answers.map((item) => item.trim()) : [],
          levels: question.kind === 'score' ? question.answers.map((item) => item.trim()) : [],
        })),
      });
      onCreated(index);
      setCreated(cleanName);
    } catch (error) {
      setRequestError(messageFrom(error));
    } finally {
      setSaving(false);
    }
  }

  function reset() {
    setCreated('');
    setName('');
    setIdField('');
    setQuestions([emptyQuestion(nextKey.current++)]);
  }

  return (
    <section className="page" aria-labelledby="create-title">
      <div className="page-heading">
        <h1 id="create-title">Create index</h1>
        <p>Choose what the index should look for in each email.</p>
      </div>
      {created ? (
        <div className="surface confirmation" role="status">
          <div className="empty-icon confirmation-icon"><CircleCheck size={26} aria-hidden="true" /></div>
          <h2>{created} is ready for email</h2>
          <p>Upload an archive to answer your questionnaire for each email and make the results searchable.</p>
          <div className="button-row">
            <a className="button button-primary" href="#upload">Upload files</a>
            <button className="button button-secondary" type="button" onClick={reset}>Create another index</button>
          </div>
        </div>
      ) : (
        <div className="create-layout">
          <form className="questionnaire" onSubmit={submit} noValidate>
            <fieldset disabled={saving} className="form-fields">
              <div className="surface index-name-card">
                <label htmlFor="name">Index name</label>
                <input id="name" value={name} maxLength={128} onChange={(event) => setName(event.target.value)}
                  placeholder="e.g. Work inbox" aria-invalid={Boolean(errors.name)} aria-describedby={errors.name ? 'name-error' : undefined} />
                {errors.name && <span className="field-error" id="name-error">{errors.name}</span>}
                <div className="field entry-id-field">
                  <label htmlFor="entry-id">Entry ID field</label>
                  <div className="select-wrap">
                    <select id="entry-id" value={idField} aria-describedby="entry-id-help"
                      onChange={(event) => setIdField(event.target.value as EntryIdField | '')}>
                      <option value="">Generated ID</option>
                      <option value="message_id">Email Message-ID (message_id)</option>
                      <option value="subject">Subject (subject)</option>
                    </select>
                    <ChevronDown className="select-chevron" size={17} aria-hidden="true" />
                  </div>
                  <p className="muted" id="entry-id-help">Emails with the same ID share one entry. A blank field uses a generated ID.</p>
                </div>
              </div>
              <div className="question-heading">
                <div>
                  <h2>Questionnaire</h2>
                  <p>Each question becomes a field on the indexed email.</p>
                </div>
              </div>
              {questions.map((question, position) => {
                const questionName = `question-name-${question.key}`;
                const prompt = `prompt-${question.key}`;
                const answers = `answers-${question.key}`;
                const label = question.kind === 'score' ? 'level' : 'option';
                return (
                  <fieldset className="surface question-card" key={question.key}>
                    <legend className="sr-only">Question {position + 1}</legend>
                    <div className="question-top">
                      <span className="question-caption"><span className="question-badge"><ListChecks size={17} aria-hidden="true" /></span> Question {position + 1}</span>
                      <button type="button" className="icon-button" aria-label={`Remove question ${position + 1}`}
                        disabled={questions.length === 1} onClick={() => setQuestions((items) => items.filter(({ key }) => key !== question.key))}>
                        <Trash2 size={17} aria-hidden="true" />
                      </button>
                    </div>
                    <div className="question-grid">
                      <div className="field">
                        <label htmlFor={questionName}>Question name</label>
                        <input id={questionName} required value={question.id} onChange={(event) => updateQuestion(question.key, { id: event.target.value })}
                          placeholder="e.g. requires_reply" aria-invalid={Boolean(errors[questionName])}
                          aria-describedby={errors[questionName] ? `${questionName}-error` : undefined} />
                        {errors[questionName] && <span className="field-error" id={`${questionName}-error`}>{errors[questionName]}</span>}
                      </div>
                      <div className="field">
                        <label htmlFor={`type-${question.key}`}>Answer type</label>
                        <div className="select-wrap">
                          <select id={`type-${question.key}`} value={question.kind} onChange={(event) => {
                            const kind = event.target.value as QuestionKind;
                            updateQuestion(question.key, { kind, answers: kind === 'noul' ? [] : ['', ''] });
                          }}>
                            {questionTypes.map((type) => <option key={type.kind} value={type.kind}>{type.label}</option>)}
                          </select>
                          <ChevronDown className="select-chevron" size={17} aria-hidden="true" />
                        </div>
                      </div>
                      <div className="field question-prompt">
                        <label htmlFor={prompt}>Question</label>
                        <input id={prompt} value={question.text} onChange={(event) => updateQuestion(question.key, { text: event.target.value })}
                          placeholder="e.g. Does this email require a reply?" aria-invalid={Boolean(errors[prompt])}
                          aria-describedby={errors[prompt] ? `${prompt}-error` : undefined} />
                        {errors[prompt] && <span className="field-error" id={`${prompt}-error`}>{errors[prompt]}</span>}
                      </div>
                    </div>
                    {question.kind !== 'noul' && (
                      <div className="answer-options">
                        <p className="field-label">{question.kind === 'score' ? 'Score levels, lowest first' : 'Choice options'}</p>
                        {question.answers.map((answer, index) => (
                          <div className="answer-row" key={index}>
                            {question.kind === 'score' && <span className="answer-number" aria-hidden="true">{index}</span>}
                            <input id={index === 0 ? answers : `${answers}-${index}`} aria-label={`${label} ${question.kind === 'score' ? index : index + 1}`}
                              value={answer} placeholder={`${question.kind === 'score' ? 'Level' : 'Option'} ${question.kind === 'score' ? index : index + 1}`}
                              aria-invalid={Boolean(errors[answers])} aria-describedby={errors[answers] ? `${answers}-error` : undefined}
                              onChange={(event) => updateQuestion(question.key, { answers: question.answers.map((item, i) => i === index ? event.target.value : item) })} />
                            <button type="button" className="icon-button" aria-label={`Remove ${label} ${index + 1}`} disabled={question.answers.length === 1}
                              onClick={() => updateQuestion(question.key, { answers: question.answers.filter((_, i) => i !== index) })}><X size={17} aria-hidden="true" /></button>
                          </div>
                        ))}
                        {errors[answers] && <span className="field-error" id={`${answers}-error`}>{errors[answers]}</span>}
                        <button type="button" className="text-button" onClick={() => updateQuestion(question.key, { answers: [...question.answers, ''] })}>
                          <Plus size={16} aria-hidden="true" /> Add {label}
                        </button>
                      </div>
                    )}
                  </fieldset>
                );
              })}
              <button className="button add-question" type="button" onClick={() => {
                const question = emptyQuestion(nextKey.current++);
                setQuestions((items) => [...items, question]);
              }}>
                <Plus size={18} aria-hidden="true" />Add question
              </button>
              {requestError && <Alert message={requestError} />}
              <div className="form-actions">
                <button className="button button-primary" type="submit">{saving ? 'Creating index…' : 'Create index'}</button>
              </div>
            </fieldset>
          </form>
          <aside className="surface type-panel" aria-labelledby="types-title">
            <h2 id="types-title">Answer types</h2>
            {questionTypes.map(({ kind, label, description, Icon }) => (
              <div className="type-entry" key={kind}>
                <span className={`type-icon ${kind}`}><Icon size={17} aria-hidden="true" /></span>
                <div><h3>{label}</h3><p>{description}</p></div>
              </div>
            ))}
          </aside>
        </div>
      )}
    </section>
  );
}
