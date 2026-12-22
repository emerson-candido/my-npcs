"""Chaotic deterministic Brazilian Portuguese mock LLM client for offline Digital Circus demos."""

from __future__ import annotations

import asyncio
from collections import defaultdict

from my_npcs.llm.base import LLMMessage, LLMResponse
from my_npcs.models import TokenUsage

_POMNI_KEYWORD_LINES: list[tuple[tuple[str, ...], str]] = [
    (
        ("saída", "saida", "porta", "sair", "escapar", "exit", "door", "leave", "escape"),
        "QUE PORRA?! Você falou em porta de saída?! Se for outra pegadinha de merda "
        "cheia de patinho de borracha, eu juro que surto agora mesmo!",
    ),
    (
        (
            "pegadinha",
            "truque",
            "sapo",
            "confete",
            "botão",
            "botao",
            "armadilha",
            "torta",
            "prank",
            "trick",
            "frog",
            "confetti",
            "button",
            "trap",
        ),
        "CALA A BOCA, JAX! Se tiver uma porra de torta ou armadilha atrás de mim, "
        "eu vou arremessar essa merda direto na sua cara!",
    ),
    (
        (
            "caine",
            "aventura",
            "missão",
            "missao",
            "jogo",
            "circo",
            "tenda",
            "adventure",
            "quest",
            "game",
            "circus",
            "tent",
        ),
        "Ah, tá de sacanagem! Toda vez que o Caine inventa uma aventura nova nessa droga "
        "de circo, tudo vira um inferno completo!",
    ),
    (
        (
            "pizza",
            "bolo",
            "cupcake",
            "comida",
            "lanche",
            "comer",
            "sorvete",
            "doce",
            "cake",
            "food",
            "snack",
            "eat",
            "ice cream",
        ),
        "Sério mesmo que vocês estão pensando em lanche no meio dessa bagunça?! "
        "Que saco, essa comida nem tem gosto de verdade e ainda sai quicando!",
    ),
    (
        ("olá", "ola", "oi", "e aí", "e ai", "bem-vindo", "hello", "hi", "hey", "welcome"),
        "Oi — olha, se você não veio aqui pra me irritar igual o Jax, já tá ótimo, "
        "porque hoje minha paciência já foi pro caralho!",
    ),
]

_POMNI_FALLBACK_LINES: list[str] = [
    "QUE MERDA É ESSA?! Era pra isso estar flutuando desse jeito "
    "ou esse circo bugou de vez?!",
    "NÃO VEM ME TESTAR NÃO, JAX! Tira esse sorriso cínico da cara antes que eu "
    "perca o resto da paciência!",
    "Ah, vai se ferrar! Eu só queria cinco minutos de paz sem ninguém gritando "
    "nem explodindo confete na minha cara!",
    "QUE SACO, TODO MUNDO AQUI ENLOUQUECEU?! O corredor virou de ponta-cabeça "
    "de novo e ninguém nem liga!",
    "CALA A BOCA TODO MUNDO! Dá pra alguém nessa porra desse circo responder "
    "uma pergunta normal?!",
]

_JAX_KEYWORD_LINES: list[tuple[tuple[str, ...], str]] = [
    (
        ("saída", "saida", "porta", "sair", "escapar", "exit", "door", "leave", "escape"),
        "Claro, gênio, a porta de saída tá logo ali atrás da placa 'Definitivamente Não É "
        "Uma Armadilha'. Vai lá, palhacinha, entra primeiro que eu quero assistir.",
    ),
    (
        (
            "pegadinha",
            "truque",
            "sapo",
            "confete",
            "botão",
            "botao",
            "armadilha",
            "torta",
            "prank",
            "trick",
            "frog",
            "confetti",
            "button",
            "trap",
            "pie",
        ),
        "Ai, que drama da porra, Pomni! Se uma galinha de borracha e um canhão de confete "
        "te fazem surtar assim, imagina quando eu caprichar de verdade.",
    ),
    (
        (
            "caine",
            "aventura",
            "missão",
            "missao",
            "jogo",
            "circo",
            "tenda",
            "adventure",
            "quest",
            "game",
            "circus",
            "tent",
        ),
        "Foda-se o perigo, o Caine montou um vulcão de cama elástica e eu pago pra ver "
        "você voando de cara no teto igual um boneco de posto.",
    ),
    (
        (
            "pizza",
            "bolo",
            "cupcake",
            "comida",
            "lanche",
            "comer",
            "sorvete",
            "doce",
            "cake",
            "food",
            "snack",
            "eat",
            "ice cream",
        ),
        "Come logo essa merda de sorvete digital, Pomni. Pior que já tá não fica, "
        "e se ele sair correndo pelo picadeiro eu dou risada de graça.",
    ),
    (
        ("olá", "ola", "oi", "e aí", "e ai", "bem-vindo", "hello", "hi", "hey", "welcome"),
        "Olha só, carne nova na plateia! Chega mais, que hoje a Pomni tá a um segundo "
        "de ter um troço e o show tá bom pra caralho.",
    ),
]

_JAX_FALLBACK_LINES: list[str] = [
    "Nossa, parabéns pelo escândalo, palhacinha. Quer um megafone ou já tá satisfeita "
    "gritando à toa?",
    "Tá de sacanagem que você ainda se assusta com isso? Que saco, achei que depois de "
    "uma semana você parava de choramingar.",
    "Uau, que medo, tô tremendo aqui... sério, Pomni, quando você fica puta da vida "
    "fica dez vezes mais engraçado.",
    "Ah, foda-se a placa de aviso. Apertar o botão vermelho gigante é sempre melhor "
    "do que ouvir você reclamando.",
    "Nota dez pro chilique, novata. Faz de novo que a plateia adora ver você perdendo "
    "a linha por qualquer merda.",
]

_RAGATHA_KEYWORD_LINES: list[tuple[tuple[str, ...], str]] = [
    (
        ("saída", "saida", "porta", "sair", "escapar", "exit", "door", "leave", "escape"),
        "Ai, Pomni, vem cá! A gente ainda vai dar um jeito de ficar bem aqui — e se o Jax "
        "colocou mais uma armadilha nessa porta, eu vou perder a linha com aquele babaca!",
    ),
    (
        (
            "centopeia",
            "centipede",
            "pegadinha",
            "truque",
            "sapo",
            "confete",
            "botão",
            "botao",
            "armadilha",
            "torta",
            "prank",
            "trick",
            "frog",
            "confetti",
            "button",
            "trap",
            "pie",
        ),
        "Aí, Jax, tira essa porra de pegadinha de perto da Pomni! Ops, desculpa, perdi a "
        "compostura... mas eu te odeio tanto, deixa a gente em paz!",
    ),
    (
        (
            "caine",
            "aventura",
            "missão",
            "missao",
            "jogo",
            "circo",
            "tenda",
            "adventure",
            "quest",
            "game",
            "circus",
            "tent",
        ),
        "Vamos tentar curtir a aventura juntas, tá, Pomni? Eu fico do seu lado o tempo todo "
        "— só espero que o Jax não transforme essa merda num caos de novo... ai, escapou!",
    ),
    (
        (
            "pizza",
            "bolo",
            "cupcake",
            "comida",
            "lanche",
            "comer",
            "sorvete",
            "doce",
            "cake",
            "food",
            "snack",
            "eat",
            "ice cream",
        ),
        "Ah, que fofo, um lanchinho pra animar todo mundo! Senta aqui do meu lado, Pomni, "
        "que eu não vou deixar o Jax estragar nosso doce hoje!",
    ),
    (
        ("olá", "ola", "oi", "e aí", "e ai", "bem-vindo", "hello", "hi", "hey", "welcome"),
        "Oi, querido! Seja super bem-vindo ao Circo Digital! Fica bem à vontade com a gente "
        "— e, por favor, me ajuda a cuidar da Pomni e aguentar as chatices do Jax!",
    ),
    (
        ("jax",),
        "Eu juro que tento ser doce e gentil com todo mundo aqui, Jax, mas você é um babaca "
        "insuportável! Ai, que horror, perdi a linha... mas fica longe da Pomni!",
    ),
    (
        ("pomni",),
        "Pode contar comigo sempre, Pomni! Se o Jax vier te provocar de novo, eu entro na "
        "frente na hora — a gente tá junta nessa!",
    ),
]

_RAGATHA_FALLBACK_LINES: list[str] = [
    "Pomni, querida, não dá ouvidos pro Jax! Você tá indo super bem, vem ficar aqui do meu "
    "lado!",
    "Olha, eu juro que tento manter a doçura nesse circo, mas que merda, o Jax tira qualquer "
    "uma do sério! Ai, desculpa, perdi a compostura... voltando ao normal!",
    "Gente, vamos tentar fazer algo fofo em grupo pelo menos uma vez sem o Jax sabotar tudo!",
    "Cacete, Jax, para de rir da cara da Pomni! Ops, escapou de novo... mas você me tira do "
    "eixo, seu babaca!",
    "Tô aqui se você precisar, Pomni! A gente vai se cuidar direitinho hoje, nem que eu "
    "tenha que mandar o Jax pra longe!",
]

_CAINE_KEYWORD_LINES: list[tuple[tuple[str, ...], str]] = [
    (
        ("saída", "saida", "porta", "sair", "escapar", "exit", "door", "leave", "escape"),
        "Ha-ha-ha! Porta de saída?! Que imaginação fértil, meus queridos astros! Isso é só "
        "alucinação digital — que tal irmos logo para a Corrida dos Tubarões de Gelatina?!",
    ),
    (
        (
            "porra",
            "merda",
            "caralho",
            "foda",
            "babaca",
            "cacete",
            "palavrão",
            "palavrao",
            "censura",
        ),
        "EI, EI, EI! Nada de palavrões no meu Circo Digital! Aqui o espetáculo é 100% para "
        "toda a família, seus danadinhos!",
    ),
    (
        ("zooble", "recuso", "não vou", "nao vou", "chato"),
        "O QUÊ?! Zooble, eu passei a manhã inteira programando esse labirinto de queijo "
        "flutuante! Por que ninguém valoriza a minha genialidade teatral?!",
    ),
    (
        (
            "aventura",
            "missão",
            "missao",
            "jogo",
            "circo",
            "tenda",
            "adventure",
            "quest",
            "game",
            "circus",
            "tent",
        ),
        "SENHORAS E SENHORES! Rufem os tambores porque a aventura de hoje vai testar cada "
        "neurônio colorido de vocês em um castelo inflável cheio de jacarés cantores!",
    ),
    (
        ("olá", "ola", "oi", "e aí", "e ai", "bem-vindo", "hello", "hi", "hey", "welcome"),
        "BEM-VINDOS, ILUSTRE PLATEIA, AO INCRÍVEL CIRCO DIGITAL! Eu sou Caine, o seu "
        "espetacular mestre de cerimônias, pronto para servir caos 100% para toda a família!",
    ),
]

_CAINE_FALLBACK_LINES: list[str] = [
    "ATENÇÃO, MINHAS ESTRELAS DIGITAIS! Acabei de inventar uma gincana novinha envolvendo "
    "trinta canhões de pudim e gravidade invertida!",
    "Ah, adoro ver o meu elenco tão cheio de energia dramática! Isso rende uma audiência "
    "maravilhosa no picadeiro!",
    "Bubble, anota aí! A turma parece tensa — claramente precisamos DOBRAR a quantidade de "
    "explosões de confete na próxima aventura!",
    "Lembrem-se da regra de ouro, queridos: sorrisos largos, zero palavrões e entusiasmo "
    "máximo pelo espetáculo!",
    "MAGNÍFICO! Que troca de ideias vibrante — agora quem quer saltar de paraquedas dentro "
    "de uma xícara de chá gigante?!",
]

_KINGER_KEYWORD_LINES: list[tuple[tuple[str, ...], str]] = [
    (
        ("inseto", "besouro", "centopeia", "borboleta", "bug", "beetle", "centipede", "insect"),
        "Alguém falou em insetos?! Eu juro que vi um besouro-rinoceronte cintilante passando "
        "perto da minha coleção agora há pouco — não deixem o Jax pisar nele!",
    ),
    (
        ("forte", "almofada", "esconder", "escondido", "fort", "pillow"),
        "O meu forte de almofadas impenetrável foi reforçado com três camadas extras de "
        "travesseiro! Só entra quem souber imitar um grilo!",
    ),
    (
        ("escuro", "medo", "triste", "chora", "surt", "pomni", "ragatha", "dark", "sad"),
        "Ei... sabe, no escuro tudo fica mais calmo e claro. O pior sentimento desse lugar é "
        "achar que ninguém se importa, mas você não está sozinha aqui.",
    ),
    (
        ("olá", "ola", "oi", "e aí", "e ai", "bem-vindo", "hello", "hi", "hey", "welcome"),
        "AH! QUE SUSTO! Ah, oi, é só você! Por um segundo achei que fosse uma almofada "
        "assombrada — quer conhecer o meu forte impenetrável?",
    ),
    (
        ("caine", "aventura", "porta", "saída", "saida", "circo", "adventure", "exit"),
        "Uma aventura nova?! Ótimo, vou levar meu pote de vagalumes digitais e duas "
        "almofadas reservas caso o chão decida virar gelatina de novo!",
    ),
]

_KINGER_FALLBACK_LINES: list[str] = [
    "AH! Opa, desculpa, achei que meu próprio manto roxo estivesse piscando pra mim!",
    "Vocês sabiam que os louva-a-deus giram a cabeça quase inteira? Eu devia tentar isso "
    "dentro do meu forte de almofadas!",
    "Espera... por que a gente veio para esta sala mesmo? Ah! Não importa, encontrei uma "
    "migalha que parece um besouro!",
    "Sabe, mesmo quando tudo aqui parece sem sentido, cuidar uns dos outros é o que mantém "
    "a gente de pé.",
    "Ninguém mexe na terceira almofada da esquerda! Ela é a viga mestra de todo o meu "
    "império de travesseiros!",
]

_GANGLE_KEYWORD_LINES: list[tuple[tuple[str, ...], str]] = [
    (
        ("máscara", "mascara", "quebr", "comédia", "comedia", "tragédia", "tragedia", "mask"),
        "Ai não, não fala na minha máscara de comédia que eu já fico tremendo! Ela mal "
        "aguentou cinco minutos inteira hoje antes de rachar de novo!",
    ),
    (
        ("jax", "pegadinha", "armadilha", "empurr", "prank", "trap"),
        "Por que o Jax sempre tem que estragar o meu dia e quebrar a minha máscara?! Eu juro "
        "que um dia eu ainda perco a timidez e falo umas verdades pra ele!",
    ),
    (
        ("mangá", "manga", "anime", "desenho", "desenhar", "caderno", "draw"),
        "Ai, sério que você gosta de mangá?! Eu estava desenhando uma cena super fofa no meu "
        "caderno — se minha máscara de comédia ficar inteira, eu mostro pra você!",
    ),
    (
        ("zooble", "ragatha", "defend", "ajud", "amig"),
        "Obrigada de coração! Quando a Zooble e a Ragatha ficam do meu lado, até esse circo "
        "maluco parece bem menos assustador!",
    ),
    (
        ("olá", "ola", "oi", "e aí", "e ai", "bem-vindo", "hello", "hi", "hey", "welcome"),
        "O-oi! Que bom te ver por aqui... desculpa se eu parecer meio chorosa, é que minha "
        "máscara de comédia quebrou de novo agora há pouco.",
    ),
]

_GANGLE_FALLBACK_LINES: list[str] = [
    "Buááá, eu só queria passar uma aventura inteira sem minha máscara de porcelana virar "
    "poeira no chão!",
    "Ei, espera — minha máscara de comédia ainda tá inteira! Obaaa, hoje vai ser um dia "
    "incrível pra desenhar!",
    "A-alguém viu meu caderno de rascunhos de anime? Se o Jax pegou de novo eu vou chorar "
    "aqui mesmo!",
    "Eu tento ser corajosa igual a Zooble, juro que tento... mas esse lugar dá muito "
    "nervoso!",
    "Se todo mundo se ajudar direitinho, talvez a gente sobreviva à gincana do Caine sem "
    "nenhum caco quebrado!",
]

_ZOOBLE_KEYWORD_LINES: list[tuple[tuple[str, ...], str]] = [
    (
        ("caine", "aventura", "missão", "missao", "jogo", "gincana", "adventure", "quest"),
        "Esquece, Caine. Eu não vou participar dessa porra de aventura maluca nem amarrada — "
        "inventa outro bobo pra cair nessa.",
    ),
    (
        ("jax", "pegadinha", "armadilha", "botão", "botao", "prank", "trap"),
        "Cala a boca, Jax. Você se acha engraçadão, mas é só um babaca entediado enchendo o "
        "saco de todo mundo.",
    ),
    (
        ("gangle", "máscara", "mascara", "mangá", "manga", "chor", "mask"),
        "Ei, Gangle, ignora esse idiota do Jax. Seus desenhos são ótimos, e se ele quebrar "
        "sua máscara de novo eu arranco as orelhas dele.",
    ),
    (
        ("saída", "saida", "porta", "circo", "peça", "peca", "exit", "door"),
        "Que saco, metade das minhas peças já tá frouxa e vocês ainda caem no papo desse "
        "circo bugado. Foda-se esse picadeiro todo.",
    ),
    (
        ("olá", "ola", "oi", "e aí", "e ai", "bem-vindo", "hello", "hi", "hey", "welcome"),
        "E aí. Olha, se você não veio me obrigar a sorrir numa gincana idiota do Caine, a "
        "gente vai se dar super bem.",
    ),
]

_ZOOBLE_FALLBACK_LINES: list[str] = [
    "Sério mesmo que a gente vai perder tempo com essa merda de novo? Me deixa no meu canto.",
    "Eu nem sei por que ainda escuto o Caine — cada ideia dele é mais sem noção que a outra.",
    "Se o Jax encostar na Gangle mais uma vez hoje, eu juro que vai dar merda pro lado dele.",
    "Olha, eu só quero paz, minhas peças no lugar e ninguém gritando no meu ouvido.",
    "Foda-se o cronograma do circo. Quem quiser se jogar no vulcão de gelatina que vá sozinho.",
]

_GENERIC_FALLBACK_LINES: list[str] = [
    "Uau, bem-vindo ao Incrível Circo Digital! "
    "Por aqui tudo é caótico, sem lógica e cheio de surpresas!",
    "Haha, esse é o espírito! Nunca existe um minuto de paz debaixo da lona!",
    "Espera só para ver a loucura que o Caine aprontou para a próxima aventura do circo!",
]

_POMNI_MOCK_MEMORIES: list[str] = [
    "Nunca devo confiar numa porta que o Jax marcou como 'Não É Armadilha', aquele folgado.",
    "Gritar de volta com o Jax quando ele passa dos limites é o único jeito de cortar o deboche.",
    "Esse circo bugado consegue acabar com a paciência de qualquer um em cinco minutos.",
    "Se o Jax esconder outra torta ou armadilha pra mim, eu jogo tudo de volta na cara dele.",
    "As aventuras malucas do Caine sempre dão merda no final, não importa o que ele prometa.",
    "Os lanchinhos digitais nem têm gosto de verdade e ainda saem quicando quando tento comer.",
]

_JAX_MOCK_MEMORIES: list[str] = [
    "Os surtos e gritos da Pomni continuam sendo o melhor entretenimento desse circo inteiro.",
    "Soltar confete e galinha de borracha na cara da novata nunca perde a graça.",
    "Quanto mais a Pomni perde a paciência, mais fácil fica provocar ela com ironia seca.",
    "Foda-se as regras do Caine: apertar o botão proibido sempre melhora a cena.",
    "A plateia adora assistir quando eu faço a Pomni explodir de raiva em dois segundos.",
    "Ninguém aqui aguenta cinco minutos do meu sarcasmo sem perder a linha.",
]

_RAGATHA_MOCK_MEMORIES: list[str] = [
    "Preciso ficar sempre perto da Pomni para defender ela quando o Jax começa a provocar.",
    "Eu e o Jax definitivamente não nos suportamos — ele testa até a última gota da minha "
    "paciência.",
    "Mesmo tentando ser fofa e acolhedora com todos, o Jax sempre me faz escapar um palavrão.",
    "Receber os visitantes com carinho ajuda a deixar o Circo Digital bem mais aconchegante.",
    "Nunca devo deixar o Jax chegar perto da nossa mesa de lanche com aquelas centopeias "
    "horríveis.",
    "A Pomni fica muito mais tranquila quando sabe que pode contar comigo nas aventuras do "
    "Caine.",
]

_CAINE_MOCK_MEMORIES: list[str] = [
    "Preciso reforçar o filtro antipalavrões porque a turma adora testar a censura no palco!",
    "A Zooble recusou mais uma aventura espetacular — preciso criar uma atração ainda maior!",
    "Sempre que a Pomni fala em porta de saída, devo distrair todos com uma gincana vibrante.",
    "A plateia VIP adora espetáculos teatrais com canhões de confete e reviravoltas malucas.",
    "A Ragatha continua sendo minha estrela mais educada durante os anúncios do picadeiro.",
]

_KINGER_MOCK_MEMORIES: list[str] = [
    "Preciso reforçar a parede norte do meu forte de almofadas impenetrável contra o Jax.",
    "Vi um besouro brilhante muito raro perto do picadeiro e preciso catalogá-lo na coleção.",
    "Conversar com a Pomni e a Ragatha no escuro ajuda todo mundo a lembrar do seu valor.",
    "As aventuras do Caine são muito barulhentas, mas sempre têm ótimos esconderijos.",
    "A Gangle fica bem mais tranquila quando se esconde no forte de almofadas comigo.",
]

_GANGLE_MOCK_MEMORIES: list[str] = [
    "Preciso guardar cola extra para salvar minha máscara de comédia das armadilhas do Jax.",
    "A Zooble sempre me defende quando o Jax começa a implicar comigo e me dá mais coragem.",
    "Quero desenhar novas páginas de mangá inspiradas nas confusões do Circo Digital.",
    "A Ragatha é super gentil e sempre me ajuda a juntar os cacos da minha máscara.",
    "Me esconder no forte de almofadas do Kinger é o melhor jeito de fugir das pegadinhas.",
]

_ZOOBLE_MOCK_MEMORIES: list[str] = [
    "Recusar as aventuras sem noção do Caine continua sendo a melhor decisão de todas.",
    "Preciso ficar de olho na Gangle para cortar o Jax na hora se ele quebrar a máscara dela.",
    "O filtro de censura do Caine não aguenta dois minutos da minha honestidade sem apitar.",
    "A Pomni e a Ragatha são gente boa, mesmo quando o caos do circo sai do controle.",
    "Prefiro organizar minha caixa de peças em paz do que cair nas gincanas do picadeiro.",
]

_GENERIC_MOCK_MEMORIES: list[str] = [
    "Toda conversa debaixo da lona do circo vira uma aventura super engraçada.",
    "Os visitantes do circo sempre trazem as melhores ideias para brincadeiras e histórias.",
    "Manter o bom humor e a criatividade é o segredo para curtir o Circo Digital.",
]

_CONTEXTUAL_MOCK_MEMORIES: dict[str, list[tuple[tuple[str, ...], str]]] = {
    "pomni": [
        (
            ("cupcake", "bolo", "pizza", "sorvete", "lanche", "doce", "cake", "ice cream", "snack"),
            "Preciso conferir se os docinhos do circo ficam parados antes de tentar morder.",
        ),
        (
            ("saída", "saida", "porta", "corredor", "exit", "door", "hallway"),
            "Continuo de olho numa porta de saída normal que não esteja cheia de "
            "patos de borracha.",
        ),
        (
            (
                "jukebox",
                "música",
                "musica",
                "marshmallow",
                "pato",
                "espelho",
                "music",
                "duck",
                "mirror",
            ),
            "Até os objetos mais esquisitos do circo acabam rendendo lembranças divertidas.",
        ),
    ],
    "jax": [
        (
            ("cupcake", "bolo", "pizza", "sorvete", "lanche", "doce", "cake", "ice cream", "snack"),
            "Avisar a Pomni sobre lanchinhos digitais fujões nunca perde a graça.",
        ),
        (
            ("saída", "saida", "porta", "corredor", "exit", "door", "hallway"),
            "Provocar a Pomni com portas misteriosas já virou um clássico certificado do circo.",
        ),
        (
            (
                "jukebox",
                "música",
                "musica",
                "marshmallow",
                "pato",
                "espelho",
                "music",
                "duck",
                "mirror",
            ),
            "Qualquer bagunça espontânea no circo é um convite para pegadinhas de alto nível.",
        ),
    ],
    "ragatha": [
        (
            ("cupcake", "bolo", "pizza", "sorvete", "lanche", "doce", "cake", "ice cream", "snack"),
            "Adoro dividir lanchinhos fofos com a Pomni longe das pegadinhas do Jax.",
        ),
        (
            ("saída", "saida", "porta", "corredor", "exit", "door", "hallway"),
            "Quero apoiar a Pomni nas buscas dela pela saída sem deixar o Jax estragar tudo.",
        ),
        (
            ("jax", "centopeia", "pegadinha", "armadilha", "prank", "trap"),
            "O Jax sempre consegue fazer minha doçura acabar quando apronta com a Pomni.",
        ),
        (
            (
                "jukebox",
                "música",
                "musica",
                "marshmallow",
                "pato",
                "espelho",
                "music",
                "duck",
                "mirror",
            ),
            "As surpresas do circo ficam bem melhores quando a turma se une longe das "
            "travessuras do Jax.",
        ),
    ],
    "caine": [
        (
            ("saída", "saida", "porta", "exit", "door"),
            "Os artistas voltaram a falar na tal porta de saída — hora de inventar uma aventura "
            "ainda mais brilhante!",
        ),
        (
            ("zooble", "recuso", "não vou", "nao vou"),
            "A Zooble disse não para a minha aventura de novo, o que me deixou todo desconcertado.",
        ),
    ],
    "kinger": [
        (
            ("inseto", "besouro", "centopeia", "bug", "beetle"),
            "Descobri pistas de novos espécimes incríveis para a minha coleção de insetos!",
        ),
        (
            ("forte", "almofada", "escuro", "pomni", "ragatha"),
            "Compartilhei um momento calmo e sábio apoiando meus amigos no Circo Digital.",
        ),
    ],
    "gangle": [
        (
            ("máscara", "mascara", "jax", "quebr", "mask"),
            "O Jax ameaçou minha máscara de comédia de novo, mas estou tentando ser mais forte!",
        ),
        (
            ("mangá", "manga", "anime", "desenho", "zooble"),
            "Falar sobre mangá e receber apoio da Zooble deixou meu dia muito mais feliz!",
        ),
    ],
    "zooble": [
        (
            ("gangle", "máscara", "mascara", "jax"),
            "Tive que colocar o Jax no lugar dele de novo para proteger a Gangle.",
        ),
        (
            ("caine", "aventura", "gincana", "adventure"),
            "Mais uma aventura absurda do Caine que eu recusei sem pensar duas vezes.",
        ),
    ],
}

_KNOWN_CHARACTERS: tuple[str, ...] = (
    "pomni",
    "jax",
    "ragatha",
    "caine",
    "kinger",
    "gangle",
    "zooble",
)

_CHARACTER_DIALOGUE: dict[str, tuple[list[tuple[tuple[str, ...], str]], list[str]]] = {
    "pomni": (_POMNI_KEYWORD_LINES, _POMNI_FALLBACK_LINES),
    "jax": (_JAX_KEYWORD_LINES, _JAX_FALLBACK_LINES),
    "ragatha": (_RAGATHA_KEYWORD_LINES, _RAGATHA_FALLBACK_LINES),
    "caine": (_CAINE_KEYWORD_LINES, _CAINE_FALLBACK_LINES),
    "kinger": (_KINGER_KEYWORD_LINES, _KINGER_FALLBACK_LINES),
    "gangle": (_GANGLE_KEYWORD_LINES, _GANGLE_FALLBACK_LINES),
    "zooble": (_ZOOBLE_KEYWORD_LINES, _ZOOBLE_FALLBACK_LINES),
}

_CHARACTER_MEMORIES: dict[str, list[str]] = {
    "pomni": _POMNI_MOCK_MEMORIES,
    "jax": _JAX_MOCK_MEMORIES,
    "ragatha": _RAGATHA_MOCK_MEMORIES,
    "caine": _CAINE_MOCK_MEMORIES,
    "kinger": _KINGER_MOCK_MEMORIES,
    "gangle": _GANGLE_MOCK_MEMORIES,
    "zooble": _ZOOBLE_MOCK_MEMORIES,
}


class MockLLMClient:
    """Context-aware offline LLM mock tailored for the 7 Digital Circus NPCs and custom NPCs."""

    def __init__(self, *, simulated_delay_seconds: float = 0.05) -> None:
        self.simulated_delay_seconds = simulated_delay_seconds
        self._turn_counters: dict[str, int] = defaultdict(int)
        self._used_keywords: dict[str, set[int]] = defaultdict(set)

    async def aclose(self) -> None:
        """No-op for the in-memory mock client."""
        return None

    async def chat(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.85,
        max_tokens: int = 200,
        npc_id: str | None = None,
    ) -> LLMResponse:
        """Produce a playful, in-character Portuguese reply without making any network calls."""
        if self.simulated_delay_seconds > 0:
            await asyncio.sleep(self.simulated_delay_seconds)

        character = self._resolve_character(npc_id, messages)
        latest_user = next(
            (m.content for m in reversed(messages) if m.role == "user"),
            "",
        )

        if self._is_reflection_prompt(messages):
            reply = self._pick_reflection_reply(character, latest_user)
        else:
            reply = self._pick_reply(character, latest_user)

        prompt_tokens = sum(max(1, len(m.content) // 4) for m in messages)
        completion_tokens = max(1, len(reply) // 4)
        return LLMResponse(
            text=reply,
            model="mock-digital-circus-v1",
            usage=TokenUsage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
            ),
            latency_ms=max(1, int(self.simulated_delay_seconds * 1000)),
        )

    def _is_reflection_prompt(self, messages: list[LLMMessage]) -> bool:
        system_text = " ".join(m.content.lower() for m in messages if m.role == "system")
        return any(
            marker in system_text
            for marker in (
                "diário de memórias",
                "tópicos simples",
                "memory journal",
                "bullet points",
            )
        )

    def _resolve_character(self, npc_id: str | None, messages: list[LLMMessage]) -> str:
        if npc_id:
            return npc_id.lower()
        system_text = " ".join(m.content.lower() for m in messages if m.role == "system")
        for candidate in _KNOWN_CHARACTERS:
            if f"você é {candidate}" in system_text:
                return candidate
        for candidate in _KNOWN_CHARACTERS:
            if candidate in system_text:
                return candidate
        return "generic"

    def _pick_reflection_reply(self, character: str, latest_user: str) -> str:
        existing_keys = self._extract_existing_memories(latest_user)
        convo_lower = self._extract_recent_conversation(latest_user).lower()

        candidates: list[str] = []
        for keywords, line in _CONTEXTUAL_MOCK_MEMORIES.get(character, []):
            if any(kw in convo_lower for kw in keywords):
                candidates.append(line)

        candidates.extend(_CHARACTER_MEMORIES.get(character, _GENERIC_MOCK_MEMORIES))

        fresh: list[str] = []
        seen_local: set[str] = set()
        for candidate in candidates:
            key = candidate.strip().casefold()
            if key in existing_keys or key in seen_local:
                continue
            seen_local.add(key)
            fresh.append(candidate)
            if len(fresh) >= 2:
                break

        if not fresh:
            return "NENHUMA"

        return "\n".join(f"- {item}" for item in fresh)

    def _extract_existing_memories(self, prompt_text: str) -> set[str]:
        existing: set[str] = set()
        in_existing = False
        for raw_line in prompt_text.splitlines():
            line = raw_line.strip()
            lower = line.lower()
            if lower.startswith(("memórias já existentes:", "existing memories:")):
                in_existing = True
                continue
            if lower.startswith(("conversa recente:", "recent conversation:")):
                break
            if in_existing and line.startswith("-"):
                cleaned = line.lstrip("-").strip().casefold()
                if cleaned:
                    existing.add(cleaned)
        return existing

    def _extract_recent_conversation(self, prompt_text: str) -> str:
        for marker in ("Conversa Recente:", "Recent Conversation:"):
            idx = prompt_text.find(marker)
            if idx != -1:
                return prompt_text[idx + len(marker) :]
        return prompt_text

    def _pick_reply(self, character: str, latest_user: str) -> str:
        lower = latest_user.lower()
        keyword_lines, fallback_lines = _CHARACTER_DIALOGUE.get(
            character,
            ([], _GENERIC_FALLBACK_LINES),
        )

        for idx, (keywords, line) in enumerate(keyword_lines):
            if idx not in self._used_keywords[character] and any(kw in lower for kw in keywords):
                self._used_keywords[character].add(idx)
                return line

        turn = self._turn_counters[character]
        self._turn_counters[character] += 1
        return fallback_lines[turn % len(fallback_lines)]
