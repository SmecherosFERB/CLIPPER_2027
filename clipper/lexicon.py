"""Vocabular pentru analiza de text: română, engleză, spaniolă. Restul semnalelor nu depind de limbă."""
import re

_HOOKS = {
    # tip -> (tipar, putere 0..1, explicație)
    "secret": (r"\b(secret\w*|nobody (?:tells|talks|knows)|no one (?:tells|talks|knows)|what (?:they|nobody)|the truth|hidden|"
               r"nimeni nu (?:\w+ )?(?:spune|zice|știe|vorbește|stie|vorbeste)|adevărul|adevarul|ascuns\w*|nadie (?:te )?(?:dice|sabe|habla)|la verdad)\b", .95, "secret"),
    "mistake": (r"\b(mistake\w*|wrong|never (?:do|say|use|buy|go|trust)|stop (?:doing|using|saying|trying)|don'?t (?:ever|do)|avoid|worst|"
                r"greșeal\w+|gresel\w+|greșit|gresit|niciodată|niciodata|nu mai|oprește-te|evit\w+|cel mai (?:rău|prost)|error\w*|nunca|jamás|deja de|peor)\b", .85, "mistake"),
    "howto": (r"\b(how (?:to|i|we|you)|here'?s (?:how|why|what)|the (?:way|trick|key|reason)|step (?:one|by)|this is (?:how|why)|"
              r"cum (?:să|sa|am|poți|poti|faci)|uite (?:cum|de ce|ce)|de aceea|trucul|motivul|cheia|cómo|así es como|la razón|el truco|la clave)\b", .7, "howto"),
    "story": (r"\b(when i was|i remember|one day|the first time|true story|let me tell you|i was (?:sitting|standing|walking)|"
              r"când eram|cand eram|îmi amintesc|imi amintesc|într-o zi|intr-o zi|prima dată|prima data|să vă (?:spun|povestesc)|sa va (?:spun|povestesc)|"
              r"cuando (?:era|yo)|recuerdo|un día|la primera vez)\b", .5, "story"),
    "contrast": (r"\b(but (?:actually|the|here)|actually|in fact|the problem is|turns out|everyone thinks|people think|most people|instead|"
                 r"de fapt|problema (?:e|este)|se pare că|toată lumea crede|toata lumea crede|majoritatea|în schimb|in schimb|"
                 r"en realidad|de hecho|el problema es|la mayoría|todo el mundo cree)\b", .65, "contrast"),
    "stakes": (r"\b(million\w*|billion\w*|thousand\w*|money|rich|broke|die|died|dead|death|kill\w*|life|lost everything|changed my life|dangerous|"
               r"milioane|milion|miliard\w*|mii de|bani|bogat|sărac|sarac|a murit|moarte|viața|viata|am pierdut|mi-a schimbat|periculos|"
               r"millones|dinero|rico|murió|muerte|vida|perdí|peligroso)\b", .6, "stakes"),
    "extreme": (r"\b(craziest|insane|crazy|unbelievable|incredible|shocking|best|biggest|greatest|most (?:\w+)|ever|only|"
                r"incredibil|nebunie|șocant|socant|cel mai|cea mai|cele mai|uimitor|unic\w*|increíble|locura|el mejor|la mejor|más grande|único)\b", .5, "extreme"),
    "you": (r"\b(you'?re?|your|imagine|listen|look|tu|tine|ție|tău|tău|tale|imaginează-ți|imagineaza-ti|ascultă|asculta|uite|te vei|"
            r"tú|tu|te|imagina|escucha|mira)\b", .35, "you"),
}
HOOKS = {k: (re.compile(p, re.I), w, r) for k, (p, w, r) in _HOOKS.items()}
QUESTION = re.compile(r"\?|^(?:and |so |but |și |deci |dar |y )?(why|how|what|who|when|where|do you|did you|have you|are you|can you|is it|"
                      r"de ce|cum|ce|cine|când|cand|unde|știi|stii|ați|ai|crezi|vrei|por qué|cómo|qué|quién|cuándo|sabes)\b", re.I)
NUMBER = re.compile(r"\d|\b(two|three|four|five|six|seven|eight|nine|ten|hundred|doi|două|doua|trei|patru|cinci|șase|sase|șapte|sapte|"
                    r"opt|nouă|noua|zece|sută|suta|sute|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|cien)\b", re.I)
# începuturi care nu au sens fără ce s-a spus înainte
DANGLING = re.compile(r"^(and|so|but|or|because|which|that|then|also|yeah|yes|no|well|okay|ok|right|he|she|they|it|this|those|these|him|them|"
                      r"și|si|deci|dar|sau|pentru că|pentru ca|care|că|ca|apoi|da|nu|păi|pai|bine|ok|el|ea|ei|ele|asta|acesta|aceasta|ăsta|"
                      r"y|pero|porque|que|entonces|también|sí|bueno|él|ella|ellos|eso|esto)\b[,]?", re.I)
WEAK = re.compile(r"^(yeah|yes|no|well|okay|ok|right|uh|um|mm|da|nu|păi|pai|bine|sí|bueno)\b", re.I)
PAYOFF = re.compile(r"\b(that'?s (?:why|how|what|it)|so (?:the|that|remember|if)|the (?:lesson|point|answer)|in the end|remember|which means|and that|"
                    r"de aceea|de asta|asta (?:e|este|înseamnă|inseamna)|lecția|lectia|ideea (?:e|este)|în final|in final|până la urmă|pana la urma|țineți minte|"
                    r"por eso|eso es|la lección|al final|recuerda)\b", re.I)
EMOTION = re.compile(r"\b(love\w*|hate\w*|fear\w*|afraid|scared|angry|cry\w*|cried|happy|sad|proud|amaz\w+|terribl\w+|horribl\w+|beautiful|painful|hurt\w*|"
                     r"funny|laugh\w*|fail\w*|fight\w*|win|won|dream\w*|heart|god|damn|wow|"
                     r"iub\w+|urăsc|urasc|frică|frica|teamă|teama|speriat|nervos|plâng\w*|plang\w*|plâns|fericit\w*|trist\w*|mândr\w+|mandr\w+|groaznic|oribil|"
                     r"frumos|durere|doare|amuzant|râs|ras|eșec|esec|luptă|lupta|câștig\w*|castig\w*|vis\w*|inim\w+|doamne|"
                     r"amor|odio|miedo|llorar|feliz|triste|orgullos\w+|terrible|hermoso|dolor|risa|ganar|sueño|corazón|dios)\b", re.I)
ADVICE = re.compile(r"\b(you (?:should|need|have to|can|must|want)|if you|make sure|try to|the best way|because|for example|"
                    r"trebuie să|trebuie sa|ar trebui|poți|poti|dacă|daca|încearc\w+|incearc\w+|cel mai bun mod|pentru că|pentru ca|de exemplu|"
                    r"deberías|tienes que|puedes|si quieres|intenta|porque|por ejemplo)\b", re.I)
FILLERS = {"um", "uh", "uhm", "umm", "uhh", "erm", "hmm", "mm", "ăă", "ăăă", "ăm", "îî", "îîî", "aaa", "ăh", "eh", "ehm", "aă", "ââ"}
PROFANITY = re.compile(r"^(fuck\w*|motherfuck\w*|shit\w*|bullshit|bitch\w*|asshole\w*|dick(?:head)?s?|cunt\w*|"
                       r"pul[aăe]\w*|pizd\w+|fut\w*|muie|căcat\w*|cacat\w*|cur(?:v\w+)|"
                       r"mierda|puta\w*|joder|coño|cabr[oó]n\w*|pendej\w+)$", re.I)
STOP = set("""the a an and or but if of to in on for with at by from as is are was were be been being it its this that these those i you he she we they me him her us them my your
his our their not no yes do does did have has had will would can could should may just so very really like know think get got go going one all about what when where who how why which
there here than then because out up down over into more most some any other only also even now well yeah okay right thing things kind lot gonna want people said say says mean
și si sau dar dacă daca de la în in pe cu un o unei unui al ale a ai am au este e sunt era erau fi fost că ca să sa se nu da mai foarte tot toate toți toti acest această aceasta asta
ăsta acel acea ce care cum când cand unde cine lui ei eu tu el ea noi voi îmi imi îți iti își isi mă ma te ne vă va le îl il lor pentru din după dupa până pana doar chiar așa asa acum
aici acolo bine deci adică adica trebuie poate fac face făcut facut spune zis avea avem aveți
el la los las un una unos y o pero si de del en con por para que es son era ser fue no sí me te se nos lo le su sus mi tu como más muy ya todo esta este eso esa porque cuando
donde quien hay está están tiene tengo así bien ahora""".split())
# Words that have a capital letter only at the start of a sentence: the transcription often forgets the full stop before them
FRESH = set("""okay ok yo yeah yep nah you your he she it they we what why how who when where which that this there these those so but and because if like now no not wait oh ooh hey wow bro dude man
let let's it's that's he's she's you're they're we're there's what's who's don't didn't can't maybe look listen thank thanks can do does did would could should is are was were have has the my all just
then also well alright actually imagine""".split())
# reclame și rugăminți pentru public: utile în videoul lung, plictisitoare într-un clip
PROMO = re.compile(r"\b(?:(?:please |hit |smash |don'?t forget to )?(?:like and )?subscrib\w*|hit the bell|link (?:is )?in (?:the |my )?(?:description|bio)|"
                   r"(?:this (?:video|episode)(?: is|'s)|today'?s) (?:brought|sponsor\w*)|sponsored by|promo code|use (?:my )?code|check out (?:our|my) (?:website|channel|patreon)|"
                   r"(?:find|follow) (?:us|me|you|this) on|thanks? (?:you )?(?:so much )?for (?:watching|listening|tuning)|on itunes|"
                   r"abon(?:ați|ati|ează|eaza|are)[\w-]*|(?:da|dă|dați|dati|lăsați|lasa|lasă)(?:-ne)? (?:un )?like|clopoțel\w*|(?:link\w*|linc) (?:este |e )?(?:în|in) (?:descriere|bio)|"
                   r"sponsor\w* (?:de|acestui|episod)|cod(?:ul)? (?:de )?(?:reducere|promo\w*)|(?:mulțumesc|multumesc|mulțumim|multumim) (?:că|ca|pentru) (?:ați|ati|vizion|urmăr|urmar)\w*|"
                   r"suscr[ií]b\w*|enlace en la descripción)", re.I)
TOKEN = re.compile(r"[^\W\d_]{3,}", re.U)


_extra: set[str] = set()  # cuvintele adăugate de utilizator în Setări


def use_extra(text: str) -> None:
    global _extra
    _extra = {w.lower() for w in re.findall(r"\w+", text)}


def is_profane(word: str) -> bool:
    w = re.sub(r"[^\w]", "", word)
    return bool(PROFANITY.match(w)) or w.lower() in _extra


def is_filler(word: str) -> bool:
    return re.sub(r"[^\w]", "", word).lower() in FILLERS


def tokens(text: str) -> list[str]:
    return [t for t in (x.lower() for x in TOKEN.findall(text)) if t not in STOP]
