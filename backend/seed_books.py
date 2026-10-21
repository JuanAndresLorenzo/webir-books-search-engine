"""Indexa 50 libros de ejemplo a través de la API (/index).

Uso (con el stack levantado):
    docker compose exec backend python seed_books.py
o desde el host:
    python backend/seed_books.py http://localhost:8000
"""
import json
import sys
import urllib.request

API_URL = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
FIRST_ID = 7  # los ids 1-6 ya se usaron para pruebas manuales

BOOKS = [
    ("1984", "George Orwell", "In a totalitarian superstate, a low-ranking party member secretly rebels against constant surveillance and the thought police."),
    ("Brave New World", "Aldous Huxley", "A future society engineers its citizens in laboratories and keeps them content with pleasure, drugs and rigid social castes."),
    ("Fahrenheit 451", "Ray Bradbury", "A fireman whose job is to burn books begins to question a society that has banned reading and independent thought."),
    ("The Hunger Games", "Suzanne Collins", "A teenage girl volunteers to take her sister's place in a televised fight to the death organized by an oppressive government."),
    ("Dune", "Frank Herbert", "The heir of a noble family is betrayed on a desert planet that produces the most valuable spice in the universe and leads its people in revolt."),
    ("Foundation", "Isaac Asimov", "A mathematician predicts the fall of a galactic empire and creates a plan to shorten the dark age that will follow."),
    ("Neuromancer", "William Gibson", "A washed-up computer hacker is hired for one last job, a heist inside cyberspace against a powerful artificial intelligence."),
    ("The Martian", "Andy Weir", "An astronaut stranded alone on Mars must use science and ingenuity to survive until a rescue mission can reach him."),
    ("Ender's Game", "Orson Scott Card", "A gifted child is trained at a military school in orbit through war games to command the fleet against an alien invasion."),
    ("The Left Hand of Darkness", "Ursula K. Le Guin", "An envoy visits an icy planet whose inhabitants have no fixed sex and struggles to understand their politics and culture."),
    ("The Lord of the Rings", "J.R.R. Tolkien", "A humble hobbit and his companions undertake a perilous journey to destroy a powerful ring and defeat a dark lord."),
    ("The Hobbit", "J.R.R. Tolkien", "A comfortable hobbit is swept into an adventure with dwarves to reclaim their mountain treasure from a dragon."),
    ("A Game of Thrones", "George R.R. Martin", "Noble families scheme, betray and wage war for control of the Iron Throne while an ancient threat rises beyond the northern wall."),
    ("The Name of the Wind", "Patrick Rothfuss", "A legendary hero recounts his youth as an orphan who enrolled in a university of magic and sought the truth about his parents' murder."),
    ("Mistborn: The Final Empire", "Brandon Sanderson", "A street thief discovers she can draw magical powers from metals and joins a crew planning to overthrow an immortal tyrant."),
    ("The Chronicles of Narnia: The Lion, the Witch and the Wardrobe", "C.S. Lewis", "Four siblings step through a wardrobe into a magical land ruled by a witch who keeps it in eternal winter."),
    ("Alice's Adventures in Wonderland", "Lewis Carroll", "A curious girl falls down a rabbit hole into a whimsical world of talking animals, nonsense and a tyrannical queen."),
    ("The Wonderful Wizard of Oz", "L. Frank Baum", "A girl from Kansas is carried by a tornado to a magical land and travels with strange companions to meet a powerful wizard."),
    ("The Shining", "Stephen King", "A writer takes a winter job as caretaker of an isolated hotel, where supernatural forces drive him toward violence against his family."),
    ("It", "Stephen King", "A group of childhood friends reunite as adults to confront a shape-shifting evil that preys on the children of their town."),
    ("The Haunting of Hill House", "Shirley Jackson", "Four people stay in a notoriously haunted mansion to investigate paranormal events, and the house begins to claim one of them."),
    ("The Strange Case of Dr Jekyll and Mr Hyde", "Robert Louis Stevenson", "A respected doctor creates a potion that transforms him into a violent alter ego, unleashing his darker nature."),
    ("The Picture of Dorian Gray", "Oscar Wilde", "A handsome young man remains eternally youthful while his portrait ages and reflects every sin he commits."),
    ("The Hound of the Baskervilles", "Arthur Conan Doyle", "Sherlock Holmes investigates the death of a nobleman on the moors, apparently killed by a legendary demonic hound."),
    ("Murder on the Orient Express", "Agatha Christie", "Detective Hercule Poirot must solve the murder of a passenger on a luxury train stranded in the snow, where everyone is a suspect."),
    ("The Girl with the Dragon Tattoo", "Stieg Larsson", "A journalist and a brilliant hacker investigate the decades-old disappearance of a young woman from a wealthy Swedish family."),
    ("Gone Girl", "Gillian Flynn", "When a woman disappears on her wedding anniversary, suspicion falls on her husband as dark secrets of their marriage emerge."),
    ("The Da Vinci Code", "Dan Brown", "A symbologist follows clues hidden in famous artworks to uncover a secret guarded by an ancient religious society."),
    ("The Silence of the Lambs", "Thomas Harris", "A young FBI trainee seeks the help of an imprisoned cannibal psychiatrist to catch a serial killer."),
    ("Pride and Prejudice", "Jane Austen", "A witty young woman and a proud wealthy gentleman overcome misunderstandings and social prejudice before falling in love."),
    ("Jane Eyre", "Charlotte Brontë", "An orphaned governess falls in love with her brooding employer, only to discover a terrible secret hidden in his mansion."),
    ("Wuthering Heights", "Emily Brontë", "The passionate and destructive love between an orphan and the daughter of the family that adopted him haunts two generations on the moors."),
    ("Romeo and Juliet", "William Shakespeare", "Two young lovers from feuding families in Verona marry in secret, leading to a tragic ending."),
    ("The Notebook", "Nicholas Sparks", "An elderly man reads to a woman with dementia the story of a summer romance between two young people separated by class."),
    ("To Kill a Mockingbird", "Harper Lee", "A lawyer in the American South defends a Black man falsely accused of a crime, seen through the eyes of his young daughter."),
    ("The Great Gatsby", "F. Scott Fitzgerald", "A mysterious millionaire throws lavish parties in the Jazz Age hoping to win back the woman he loved years before."),
    ("The Catcher in the Rye", "J.D. Salinger", "A disillusioned teenager wanders New York City after being expelled from school, rejecting the phoniness of the adult world."),
    ("Moby-Dick", "Herman Melville", "A sailor joins a whaling ship whose obsessed captain hunts the giant white whale that took his leg."),
    ("The Old Man and the Sea", "Ernest Hemingway", "An aging fisherman struggles for days alone at sea to catch an enormous marlin."),
    ("Treasure Island", "Robert Louis Stevenson", "A boy finds a treasure map and sets sail on a voyage full of pirates, mutiny and buried gold."),
    ("Twenty Thousand Leagues Under the Seas", "Jules Verne", "A professor is held captive aboard a mysterious submarine whose captain explores the wonders of the ocean depths."),
    ("Around the World in Eighty Days", "Jules Verne", "An English gentleman bets that he can travel around the globe in eighty days, racing across continents by train and steamship."),
    ("Robinson Crusoe", "Daniel Defoe", "A castaway survives for decades on a deserted island, building shelter, farming and eventually rescuing a native companion."),
    ("One Hundred Years of Solitude", "Gabriel García Márquez", "The rise and fall of a family across seven generations in the magical town of Macondo, where the extraordinary is ordinary."),
    ("Don Quixote", "Miguel de Cervantes", "An old gentleman who has read too many chivalric romances becomes a self-proclaimed knight and sets out with his loyal squire."),
    ("Crime and Punishment", "Fyodor Dostoevsky", "A poor student in Saint Petersburg murders a pawnbroker and is consumed by guilt and paranoia as a detective closes in."),
    ("War and Peace", "Leo Tolstoy", "Aristocratic Russian families live through love, loss and the Napoleonic invasion of Russia."),
    ("Sapiens: A Brief History of Humankind", "Yuval Noah Harari", "A non-fiction account of how Homo sapiens evolved and came to dominate the planet through cognitive, agricultural and scientific revolutions."),
    ("A Brief History of Time", "Stephen Hawking", "A popular science book explaining black holes, the Big Bang and the nature of time and space for general readers."),
    ("The Diary of a Young Girl", "Anne Frank", "The diary of a Jewish teenager hiding with her family from the Nazis in a secret annex in Amsterdam during World War II."),
]


def index_book(doc_id: int, title: str, author: str, text: str) -> None:
    body = json.dumps({
        "id": str(doc_id),
        "text": text,
        "metadata": {"title": title, "authors": [author]},
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{API_URL}/index",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req) as res:
        res.read()


if __name__ == "__main__":
    for offset, (title, author, text) in enumerate(BOOKS):
        index_book(FIRST_ID + offset, title, author, text)
        print(f"[{FIRST_ID + offset}] {title}")
    print(f"{len(BOOKS)} libros indexados.")
