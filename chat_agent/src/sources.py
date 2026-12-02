import re
from dataclasses import dataclass, field


@dataclass
class EmailSources:
    by_id: dict[str, dict] = field(default_factory=dict)
    next_number: int = 1

    def copy(self):
        return EmailSources(self.by_id.copy(), self.next_number)

    def add_references(self, results: dict) -> dict:
        references = {}
        ids, metadata = results.get('ids') or [], results.get('metadatas') or []
        groups = zip(ids, metadata) if ids and isinstance(ids[0], list) else [(ids, metadata)]
        for group_ids, group_metadata in groups:
            for email_id, email in zip(group_ids, group_metadata or []):
                if not isinstance(email_id, str) or not isinstance(email, dict):
                    continue
                if email_id not in self.by_id:
                    self.by_id[email_id] = {
                        'id': email_id,
                        'number': self.next_number,
                        'subject': email.get('subject') or '(No subject)',
                        'sender': email.get('sender_name') or email.get('sender_email'),
                        'date': email.get('date'),
                        'excerpt': self.excerpt(email.get('body') or ''),
                    }
                    self.next_number += 1
                references[email_id] = self.by_id[email_id]['number']

        if len(self.by_id) > 200:
            self.by_id = dict(list(self.by_id.items())[-200:])
        return {**results, 'citation_numbers_by_email_id': references}

    def cited_in(self, text: str) -> list[dict]:
        numbers = {source['number']: source for source in self.by_id.values()}
        markers = dict.fromkeys(int(number) for number in re.findall(r'\[(\d{1,9})\]', text))
        return [numbers[marker] for marker in markers if marker in numbers]

    @staticmethod
    def excerpt(body: str) -> str:
        text = ' '.join(body.split())
        return text if len(text) <= 300 else text[:299].rstrip() + '…'
