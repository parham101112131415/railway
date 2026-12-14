/* NOIR shop / extras / i18n (window.NOIRX).
   Ported from noir-shop-test/shop-test.html (shop render, PF_ART profile SVG
   art, LANGS/TR/CATS_I18N/RAR_I18N i18n, extras sections, owner panel) onto
   the live API contract (/api/x/*). Core exposes window.NOIR with
   {S, api, toast, render, go, setMe, avatarSVG, demo, fa, esc, ...} and
   routes data-act="x-*" clicks plus data-xinput / data-xchange events to
   NOIRX.handle(act, dataset, el). Self-contained IIFE, no external deps. */
(() => {
'use strict';

const esc = s => (window.NOIR && window.NOIR.esc)
  ? window.NOIR.esc(s)
  : String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const $ = (s, r = document) => r.querySelector(s);

/* ------------------------------------------------ i18n data (from test) */
const LANGS=[['fa','فارسی','rtl','fa-IR'],['en','English','ltr','en-US'],['ar','العربية','rtl','ar-EG'],['tr','Türkçe','ltr','tr-TR'],['ru','Русский','ltr','ru-RU'],['de','Deutsch','ltr','de-DE'],['fr','Français','ltr','fr-FR'],['es','Español','ltr','es-ES'],['it','Italiano','ltr','it-IT'],['pt','Português','ltr','pt-PT'],['hi','हिन्दी','ltr','hi-IN'],['zh','中文','ltr','zh-CN'],['ja','日本語','ltr','ja-JP'],['ko','한국어','ltr','ko-KR'],['ur','اردو','rtl','ur-PK'],['ps','پښتو','rtl','ps-AF'],['ku','کوردی','rtl','ckb-IQ'],['az','Azərbaycan','ltr','az-AZ'],['uz',"O'zbek",'ltr','uz-UZ'],['kk','Қазақша','ltr','kk-KZ']];
const KEYS=['banner','shop','desc','search','sortDef','sortLo','sortHi','ownedOnly','freeCoins','level','levelUp','games','offline','all','deal','buy','equip','unequip','ownAll','needLevel','notFound','previewSub','othersSee','dark','light','owner','play','roll','yourTurn','botTurn','won','lost','players','start','createRoom','joinRoom','waiting','roomCode','back','score','trump','pickTrump','onlineNote','adminNote','roleUser','roleAdmin','roleOwner','giveCoins','apply','setLevel','dealPct','pickItem','newPrice','setPrice','showItem','hidden','visible','reset','addItem','delItem','itemNamePh','price','category','admins','addAdmin','remove','stats'];
const TR={
fa:['🧪 نسخه‌ی تستی فروشگاه — هنوز به ربات اضافه نشده. سکه‌ها الکی‌ان، هرچی خواستی بخر و تست کن.','فروشگاه','سکه رو با بازی کردن و جایزه‌ی روزانه می‌گیری. هر چیزی که می‌خری همین‌جا روی پروفایلت اثر می‌ذاره.','جست‌وجوی آیتم…','ترتیب پیش‌فرض','ارزان‌ترین','گران‌ترین','فقط مال من','+۱۰۰۰ سکه‌ی تستی','سطح من','ببرش بالا','🎮 بازی آنلاین رقابتی','🕹️ بازی آفلاین (تک‌نفره)','همه','پیشنهاد امروز','بخر','فعال کن','غیرفعال کن','همه‌ش مال توئه','سطح لازم:','چیزی پیدا نشد 😅','پیش‌نمایش پروفایلت — هرچی استفاده کنی همین‌جا می‌بینیش','کاربرهای دیگه پروفایلت رو همین‌جوری می‌بینن','🌙 تاریک','☀️ روشن','👑 پنل ادمین و مالک','بازی کن','🎲 تاس بنداز','نوبت توئه','نوبت حریفه…','🎉 بردی!','باختی 😅','بازیکن','شروع بازی','ساخت اتاق','ورود به اتاق','منتظر بازیکن‌ها… (توی تست بات‌ها میان)','کد اتاق','برگرد','امتیاز','حکم','حکم رو انتخاب کن','⚠️ توی تست، صندلی‌های خالی رو بات پر می‌کنه؛ آنلاین واقعی به سرور ربات و تأیید پرهام نیاز داره.','این پنل فقط برای ادمین و مالکه. توی نسخه‌ی واقعی دسترسی با آیدی عددی تلگرام سمت سرور چک می‌شه.','👤 کاربر عادی','🛡️ ادمین','👑 مالک','سکه بده','اعمال کن','سطح کاربر','تخفیف پیشنهاد امروز ٪','انتخاب آیتم برای ویرایش','قیمت جدید','ثبت قیمت','نمایش این آیتم در فروشگاه','🚫 مخفیه','✅ نمایش داده می‌شه','ریست خریدها و قیمت‌ها','افزودن آیتم جدید','حذف این آیتم','اسم آیتم','قیمت','دسته','ادمین‌ها','افزودن ادمین (آیدی عددی)','حذف','آمار'],
en:['🧪 Test shop — not in the bot yet. Coins are fake; buy and test anything.','Shop','Earn coins by playing and daily rewards. Everything you buy shows on your profile here.','Search items…','Default order','Cheapest','Most expensive','Mine only','+1000 test coins','My level','Level up','🎮 Online competitive games','🕹️ Offline games (single player)','All',"Today's deal",'Buy','Equip','Unequip','You own it all','Needs level','Nothing found 😅','Your profile preview — whatever you use shows here','Other users see your profile like this','🌙 Dark','☀️ Light','👑 Admin & owner panel','Play','🎲 Roll','Your turn','Rival turn…','🎉 You won!','You lost 😅','players','Start game','Create room','Join room','Waiting for players… (bots join in test)','Room code','Back','Score','Trump','Pick the trump suit','⚠️ In test, bots fill empty seats; real online needs the bot server + Parham approval.','This panel is only for admins and the owner. In the real version access is checked server-side by Telegram user ID.','👤 Normal user','🛡️ Admin','👑 Owner','Give coins','Apply','User level','Daily deal %','Pick an item to edit','New price','Set price','Show this item in shop','🚫 Hidden','✅ Visible','Reset owned & prices','Add new item','Delete this item','Item name','Price','Category','Admins','Add admin (numeric ID)','Remove','Stats'],
ar:['🧪 متجر تجريبي — لم يُضف إلى البوت بعد. العملات وهمية، اشترِ وجرّب.','المتجر','اكسب العملات باللعب والمكافأة اليومية. كل ما تشتريه يظهر على ملفك هنا.','ابحث عن عنصر…','الترتيب الافتراضي','الأرخص','الأغلى','ما أملكه فقط','+1000 عملة تجريبية','مستواي','ارفعه','🎮 ألعاب تنافسية أونلاين','🕹️ ألعاب أوفلاين (فردي)','الكل','عرض اليوم','اشترِ','فعّل','ألغِ التفعيل','تملك الكل','يحتاج مستوى','لا شيء 😅','معاينة ملفك — ما تستخدمه يظهر هنا','يرى المستخدمون ملفك هكذا','🌙 داكن','☀️ فاتح','👑 لوحة الأدمن والمالك','العب','🎲 ارمِ النرد','دورك','دور الخصم…','🎉 فزت!','خسرت 😅','لاعبون','ابدأ اللعب','إنشاء غرفة','دخول غرفة','بانتظار اللاعبين… (بوتات في التجربة)','رمز الغرفة','رجوع','النقاط','الحكم','اختر الحكم','⚠️ في التجربة البوتات تملأ المقاعد؛ الأونلاين الحقيقي يحتاج خادم البوت وموافقة برهام.','هذه اللوحة للأدمن والمالك فقط. في النسخة الحقيقية يُفحص الوصول برقم تلغرام في الخادم.','👤 مستخدم عادي','🛡️ أدمن','👑 مالك','امنح عملات','طبّق','مستوى المستخدم','خصم عرض اليوم ٪','اختر عنصرًا للتعديل','سعر جديد','ثبّت السعر','إظهار هذا العنصر في المتجر','🚫 مخفي','✅ ظاهر','تصفير المشتريات والأسعار','إضافة عنصر جديد','حذف هذا العنصر','اسم العنصر','السعر','الفئة','الأدمن','إضافة أدمن (رقم)','حذف','إحصائيات'],
tr:['🧪 Test mağaza — henüz botta değil. Paralar sahte; istediğini al ve dene.','Mağaza','Oynayarak ve günlük ödülle para kazan. Aldığın her şey profilinde burada görünür.','Ürün ara…','Varsayılan sıra','En ucuz','En pahalı','Sadece benimkiler','+1000 test parası','Seviyem','Yükselt','🎮 Online rekabetçi oyunlar','🕹️ Çevrimdışı oyunlar (tek kişilik)','Tümü','Günün teklifi','Satın al','Kuşan','Çıkar','Hepsi senin','Gereken seviye','Bulunamadı 😅','Profil önizlemen — kullandığın burada görünür','Diğerleri profilini böyle görür','🌙 Koyu','☀️ Açık','👑 Admin ve sahip paneli','Oyna','🎲 Zar at','Sıra sende','Rakibin sırası…','🎉 Kazandın!','Kaybettin 😅','oyuncu','Oyunu başlat','Oda kur','Odaya gir','Oyuncular bekleniyor… (testte botlar gelir)','Oda kodu','Geri','Skor','Koz','Kozu seç','⚠️ Testte boş koltukları botlar doldurur; gerçek online bot sunucusu + Parham onayı ister.','Bu panel sadece admin ve sahip içindir. Gerçek sürümde erişim Telegram ID ile sunucuda kontrol edilir.','👤 Normal kullanıcı','🛡️ Admin','👑 Sahip','Para ver','Uygula','Kullanıcı seviyesi','Günlük teklif %','Düzenlenecek ürün','Yeni fiyat','Fiyatı kaydet','Bu ürünü mağazada göster','🚫 Gizli','✅ Görünür','Alınanları ve fiyatları sıfırla','Yeni ürün ekle','Bu ürünü sil','Ürün adı','Fiyat','Kategori','Adminler','Admin ekle (sayısal ID)','Sil','İstatistik'],
ru:['🧪 Тестовый магазин — ещё не в боте. Монеты фейковые; покупай и тестируй.','Магазин','Зарабатывай монеты игрой и ежедневной наградой. Всё купленное видно в профиле здесь.','Поиск товаров…','По умолчанию','Сначала дешевле','Сначала дороже','Только мои','+1000 тестовых монет','Мой уровень','Повысить','🎮 Онлайн соревновательные игры','🕹️ Оффлайн игры (один игрок)','Все','Предложение дня','Купить','Надеть','Снять','Всё твоё','Нужен уровень','Ничего не найдено 😅','Предпросмотр профиля — что используешь, то видно здесь','Другие видят твой профиль так','🌙 Тёмная','☀️ Светлая','👑 Панель админа и владельца','Играть','🎲 Бросить кубик','Твой ход','Ход соперника…','🎉 Победа!','Поражение 😅','игроков','Начать игру','Создать комнату','Войти в комнату','Ожидание игроков… (в тесте боты)','Код комнаты','Назад','Счёт','Козырь','Выбери козырь','⚠️ В тесте пустые места занимают боты; настоящий онлайн требует сервер бота и одобрение Пархама.','Эта панель только для админов и владельца. В реальной версии доступ проверяется по Telegram ID на сервере.','👤 Обычный пользователь','🛡️ Админ','👑 Владелец','Дать монеты','Применить','Уровень пользователя','Скидка дня %','Товар для правки','Новая цена','Сохранить цену','Показывать товар в магазине','🚫 Скрыт','✅ Виден','Сбросить покупки и цены','Добавить товар','Удалить товар','Название','Цена','Категория','Админы','Добавить админа (ID)','Удалить','Статистика'],
de:['🧪 Test-Shop — noch nicht im Bot. Münzen sind fake; kaufe und teste alles.','Shop','Verdiene Münzen durch Spielen und Tagesbonus. Alles Gekaufte erscheint hier in deinem Profil.','Artikel suchen…','Standard','Günstigste','Teuerste','Nur meine','+1000 Testmünzen','Mein Level','Level up','🎮 Online-Wettkampfspiele','🕹️ Offline-Spiele (Einzelspieler)','Alle','Angebot des Tages','Kaufen','Ausrüsten','Ablegen','Alles deins','Braucht Level','Nichts gefunden 😅','Profilvorschau — was du nutzt, siehst du hier','Andere sehen dein Profil so','🌙 Dunkel','☀️ Hell','👑 Admin- & Besitzerpanel','Spielen','🎲 Würfeln','Du bist dran','Gegner ist dran…','🎉 Gewonnen!','Verloren 😅','Spieler','Spiel starten','Raum erstellen','Raum beitreten','Warte auf Spieler… (Bots im Test)','Raumcode','Zurück','Punkte','Trumpf','Trumpf wählen','⚠️ Im Test füllen Bots leere Plätze; echtes Online braucht Bot-Server + Parhams OK.','Dieses Panel ist nur für Admins und Besitzer. Echt wird der Zugang per Telegram-ID serverseitig geprüft.','👤 Normaler Nutzer','🛡️ Admin','👑 Besitzer','Münzen geben','Anwenden','Nutzerlevel','Tagesangebot %','Artikel bearbeiten','Neuer Preis','Preis setzen','Artikel im Shop zeigen','🚫 Versteckt','✅ Sichtbar','Käufe & Preise zurücksetzen','Neuen Artikel hinzufügen','Artikel löschen','Artikelname','Preis','Kategorie','Admins','Admin hinzufügen (ID)','Entfernen','Statistik'],
fr:['🧪 Boutique test — pas encore dans le bot. Pièces fictives; achète et teste.','Boutique','Gagne des pièces en jouant et avec le bonus quotidien. Tout achat apparaît sur ton profil ici.','Rechercher…','Par défaut','Moins cher','Plus cher','Les miens','+1000 pièces test','Mon niveau','Monter','🎮 Jeux compétitifs en ligne','🕹️ Jeux hors ligne (solo)','Tout','Offre du jour','Acheter','Équiper','Retirer','Tout est à toi','Niveau requis','Rien trouvé 😅','Aperçu du profil — ce que tu utilises s’affiche ici','Les autres voient ton profil ainsi','🌙 Sombre','☀️ Clair','👑 Panneau admin et propriétaire','Jouer','🎲 Lancer le dé','À toi','Au rival…','🎉 Gagné !','Perdu 😅','joueurs','Commencer','Créer un salon','Rejoindre','Attente des joueurs… (bots en test)','Code du salon','Retour','Score','Atout','Choisis l’atout','⚠️ En test, des bots remplissent les places; le vrai en ligne exige le serveur du bot + accord de Parham.','Panneau réservé aux admins et au propriétaire. En vrai, accès vérifié par ID Telegram côté serveur.','👤 Utilisateur normal','🛡️ Admin','👑 Propriétaire','Donner des pièces','Appliquer','Niveau utilisateur','Offre du jour %','Article à modifier','Nouveau prix','Fixer le prix','Afficher dans la boutique','🚫 Masqué','✅ Visible','Réinitialiser achats et prix','Ajouter un article','Supprimer cet article','Nom','Prix','Catégorie','Admins','Ajouter admin (ID)','Retirer','Stats'],
es:['🧪 Tienda de prueba — aún no está en el bot. Monedas falsas; compra y prueba.','Tienda','Gana monedas jugando y con recompensa diaria. Todo lo que compras se ve en tu perfil aquí.','Buscar artículos…','Orden predeterminado','Más barato','Más caro','Solo míos','+1000 monedas de prueba','Mi nivel','Subir nivel','🎮 Juegos competitivos online','🕹️ Juegos offline (un jugador)','Todo','Oferta del día','Comprar','Equipar','Quitar','Todo tuyo','Nivel necesario','Nada encontrado 😅','Vista previa de tu perfil — lo que uses se ve aquí','Otros ven tu perfil así','🌙 Oscuro','☀️ Claro','👑 Panel admin y dueño','Jugar','🎲 Tirar dado','Tu turno','Turno del rival…','🎉 ¡Ganaste!','Perdiste 😅','jugadores','Empezar','Crear sala','Unirse','Esperando jugadores… (bots en prueba)','Código de sala','Atrás','Puntos','Triunfo','Elige triunfo','⚠️ En prueba los bots ocupan sitios; online real necesita servidor del bot + aprobación de Parham.','Panel solo para admins y dueño. En real el acceso se verifica por ID de Telegram en servidor.','👤 Usuario normal','🛡️ Admin','👑 Dueño','Dar monedas','Aplicar','Nivel de usuario','Oferta diaria %','Artículo a editar','Precio nuevo','Fijar precio','Mostrar en tienda','🚫 Oculto','✅ Visible','Reiniciar compras y precios','Añadir artículo','Borrar artículo','Nombre','Precio','Categoría','Admins','Añadir admin (ID)','Quitar','Estadísticas'],
it:['🧪 Negozio test — non ancora nel bot. Monete finte; compra e prova.','Negozio','Guadagna monete giocando e col premio giornaliero. Ogni acquisto appare sul profilo qui.','Cerca oggetti…','Ordine predefinito','Più economico','Più caro','Solo miei','+1000 monete test','Mio livello','Sali di livello','🎮 Giochi competitivi online','🕹️ Giochi offline (singolo)','Tutti','Offerta del giorno','Compra','Equipaggia','Togli','È tutto tuo','Livello richiesto','Niente trovato 😅','Anteprima profilo — ciò che usi si vede qui','Gli altri vedono il tuo profilo così','🌙 Scuro','☀️ Chiaro','👑 Pannello admin e proprietario','Gioca','🎲 Tira il dado','Tocca a te','Turno rivale…','🎉 Hai vinto!','Hai perso 😅','giocatori','Inizia','Crea stanza','Entra','Attesa giocatori… (bot nel test)','Codice stanza','Indietro','Punti','Briscola','Scegli la briscola','⚠️ Nel test i bot riempiono i posti; online vero richiede server bot + ok di Parham.','Pannello solo per admin e proprietario. Nel reale accesso verificato via ID Telegram sul server.','👤 Utente normale','🛡️ Admin','👑 Proprietario','Dai monete','Applica','Livello utente','Offerta giornaliera %','Oggetto da modificare','Nuovo prezzo','Imposta prezzo','Mostra nel negozio','🚫 Nascosto','✅ Visibile','Reset acquisti e prezzi','Aggiungi oggetto','Elimina oggetto','Nome','Prezzo','Categoria','Admin','Aggiungi admin (ID)','Rimuovi','Statistiche'],
pt:['🧪 Loja de teste — ainda não está no bot. Moedas falsas; compra e testa.','Loja','Ganha moedas jogando e com recompensa diária. Tudo que compras aparece no perfil aqui.','Procurar itens…','Ordem padrão','Mais barato','Mais caro','Só meus','+1000 moedas de teste','Meu nível','Subir nível','🎮 Jogos competitivos online','🕹️ Jogos offline (um jogador)','Tudo','Oferta do dia','Comprar','Equipar','Remover','Tudo teu','Nível necessário','Nada encontrado 😅','Prévia do perfil — o que usas aparece aqui','Outros veem teu perfil assim','🌙 Escuro','☀️ Claro','👑 Painel admin e dono','Jogar','🎲 Rolar dado','Tua vez','Vez do rival…','🎉 Ganhaste!','Perdeste 😅','jogadores','Começar','Criar sala','Entrar','Esperando jogadores… (bots no teste)','Código da sala','Voltar','Pontos','Trunfo','Escolhe o trunfo','⚠️ No teste bots ocupam lugares; online real precisa servidor do bot + aprovação do Parham.','Painel só para admins e dono. No real acesso verificado por ID Telegram no servidor.','👤 Utilizador normal','🛡️ Admin','👑 Dono','Dar moedas','Aplicar','Nível do utilizador','Oferta diária %','Item a editar','Novo preço','Definir preço','Mostrar na loja','🚫 Oculto','✅ Visível','Repor compras e preços','Adicionar item','Apagar item','Nome','Preço','Categoria','Admins','Adicionar admin (ID)','Remover','Estatísticas'],
hi:['🧪 टेस्ट दुकान — अभी बॉट में नहीं। सिक्के नकली हैं; खरीदो और टेस्ट करो।','दुकान','खेलकर और दैनिक इनाम से सिक्के कमाओ। खरीदी हर चीज़ प्रोफ़ाइल पर यहाँ दिखती है।','आइटम खोजो…','डिफ़ॉल्ट क्रम','सबसे सस्ता','सबसे महंगा','सिर्फ़ मेरे','+1000 टेस्ट सिक्के','मेरा लेवल','लेवल बढ़ाओ','🎮 ऑनलाइन प्रतियोगी गेम','🕹️ ऑफ़लाइन गेम (एक खिलाड़ी)','सभी','आज का ऑफ़र','खरीदो','लगाओ','हटाओ','सब तुम्हारा','लेवल चाहिए','कुछ नहीं मिला 😅','प्रोफ़ाइल झलक — जो लगाओगे यहाँ दिखेगा','दूसरे तुम्हारी प्रोफ़ाइल ऐसे देखते हैं','🌙 डार्क','☀️ लाइट','👑 एडमिन व मालिक पैनल','खेलो','🎲 पासा फेंको','तुम्हारी बारी','प्रतिद्वंद्वी की बारी…','🎉 तुम जीते!','तुम हारे 😅','खिलाड़ी','गेम शुरू करो','रूम बनाओ','रूम में आओ','खिलाड़ियों का इंतज़ार… (टेस्ट में बॉट)','रूम कोड','वापस','स्कोर','तुरुप','तुरुप चुनो','⚠️ टेस्ट में खाली सीट बॉट भरते हैं; असली ऑनलाइन के लिए बॉट सर्वर + परहाम की मंज़ूरी चाहिए।','यह पैनल सिर्फ़ एडमिन व मालिक के लिए है। असली में पहुँच Telegram ID से सर्वर पर जाँची जाती है।','👤 सामान्य उपयोगकर्ता','🛡️ एडमिन','👑 मालिक','सिक्के दो','लागू करो','उपयोगकर्ता लेवल','दैनिक ऑफ़र %','बदलने का आइटम','नई कीमत','कीमत लगाओ','दुकान में दिखाओ','🚫 छिपा','✅ दिख रहा','खरीद व कीमत रीसेट','नया आइटम जोड़ो','आइटम हटाओ','नाम','कीमत','श्रेणी','एडमिन','एडमिन जोड़ो (ID)','हटाओ','आँकड़े'],
zh:['🧪 测试商店 — 还没加到机器人。金币是假的，随便买来测试。','商店','通过游戏和每日奖励赚金币。买的东西都会显示在你的资料上。','搜索物品…','默认顺序','最便宜','最贵','只看我的','+1000 测试金币','我的等级','升级','🎮 在线竞技游戏','🕹️ 离线游戏（单人）','全部','今日特惠','购买','装备','卸下','全部归你','需要等级','没找到 😅','资料预览 — 你用的都会显示在这里','别人这样看你的资料','🌙 深色','☀️ 浅色','👑 管理员与所有者面板','开始玩','🎲 掷骰子','轮到你','对手回合…','🎉 你赢了！','你输了 😅','名玩家','开始游戏','创建房间','加入房间','等待玩家…（测试中机器人加入）','房间代码','返回','分数','主牌','选择主牌花色','⚠️ 测试中机器人填补空位；真正在线需要机器人服务器 + Parham 批准。','此面板仅供管理员和所有者。正式版在服务器按 Telegram ID 校验。','👤 普通用户','🛡️ 管理员','👑 所有者','给金币','应用','用户等级','每日特惠 %','选择要编辑的物品','新价格','设定价格','在商店显示','🚫 已隐藏','✅ 显示中','重置购买与价格','添加新物品','删除此物品','名称','价格','类别','管理员','添加管理员（数字ID）','移除','统计'],
ja:['🧪 テストショップ — まだボット未搭載。コインは偽物、買ってテストして。','ショップ','プレイとデイリー報酬でコインを稼ごう。買った物はプロフィールに表示される。','アイテム検索…','デフォルト順','安い順','高い順','自分のだけ','+1000 テストコイン','私のレベル','レベルアップ','🎮 オンライン対戦ゲーム','🕹️ オフラインゲーム（一人用）','すべて','今日の特価','買う','装備','外す','全部あなたの物','必要レベル','見つからない 😅','プロフィールプレビュー — 使う物がここに表示','他の人にはこう見える','🌙 ダーク','☀️ ライト','👑 管理者・オーナーパネル','プレイ','🎲 サイコロを振る','あなたの番','相手の番…','🎉 勝ち！','負け 😅','人','ゲーム開始','ルーム作成','ルーム参加','プレイヤー待ち…（テストはボット）','ルームコード','戻る','スコア','切り札','切り札を選ぶ','⚠️ テストではボットが空席を埋める。本当のオンラインはボットサーバー＋Parhamの承認が必要。','このパネルは管理者とオーナー専用。本番はサーバーでTelegram ID確認。','👤 一般ユーザー','🛡️ 管理者','👑 オーナー','コインを渡す','適用','ユーザーレベル','デイリー特価 %','編集するアイテム','新価格','価格設定','ショップに表示','🚫 非表示','✅ 表示中','購入と価格リセット','新規アイテム追加','アイテム削除','名前','価格','カテゴリ','管理者','管理者追加（ID）','削除','統計'],
ko:['🧪 테스트 상점 — 아직 봇에 없음. 코인은 가짜, 사서 테스트해.','상점','게임과 일일 보상으로 코인을 벌어. 산 것은 프로필에 여기 표시돼.','아이템 검색…','기본 순서','가장 싼','가장 비싼','내 것만','+1000 테스트 코인','내 레벨','레벨업','🎮 온라인 경쟁 게임','🕹️ 오프라인 게임 (1인)','전체','오늘의 할인','구매','장착','해제','전부 네 것','필요 레벨','없음 😅','프로필 미리보기 — 사용하는 게 여기 보여','다른 사람은 이렇게 봐','🌙 다크','☀️ 라이트','👑 관리자·소유자 패널','플레이','🎲 주사위 굴리기','네 차례','상대 차례…','🎉 승리!','패배 😅','명','게임 시작','방 만들기','방 들어가기','플레이어 대기… (테스트는 봇)','방 코드','뒤로','점수','트럼프','트럼프 선택','⚠️ 테스트에선 봇이 빈자리를 채워; 진짜 온라인은 봇 서버 + Parham 승인 필요.','이 패널은 관리자와 소유자 전용. 실제론 서버에서 Telegram ID 확인.','👤 일반 사용자','🛡️ 관리자','👑 소유자','코인 주기','적용','사용자 레벨','일일 할인 %','편집할 아이템','새 가격','가격 설정','상점에 표시','🚫 숨김','✅ 표시 중','구매·가격 초기화','새 아이템 추가','아이템 삭제','이름','가격','카테고리','관리자','관리자 추가 (ID)','제거','통계'],
ur:['🧪 ٹیسٹ دکان — ابھی بوٹ میں نہیں۔ سکے نقلی ہیں؛ خریدو اور ٹیسٹ کرو۔','دکان','کھیل کر اور روزانہ انعام سے سکے کماؤ۔ خریدی ہر چیز پروفائل پر یہاں دکھتی ہے۔','آئٹم تلاش کرو…','ڈیفالٹ ترتیب','سب سے سستا','سب سے مہنگا','صرف میرے','+1000 ٹیسٹ سکے','میرا لیول','لیول بڑھاؤ','🎮 آن لائن مقابلہ گیمز','🕹️ آف لائن گیمز (اکیلا)','سب','آج کی آفر','خریدو','لگاؤ','ہٹاؤ','سب تمہارا','لیول چاہیے','کچھ نہیں ملا 😅','پروفائل جھلک — جو لگاؤ گے یہاں دکھے گا','دوسرے تمہاری پروفائل ایسے دیکھتے ہیں','🌙 ڈارک','☀️ لائٹ','👑 ایڈمن و مالک پینل','کھیلو','🎲 پاسا پھینکو','تمہاری باری','حریف کی باری…','🎉 تم جیتے!','تم ہارے 😅','کھلاڑی','گیم شروع کرو','روم بناؤ','روم میں آؤ','کھلاڑیوں کا انتظار… (ٹیسٹ میں بوٹ)','روم کوڈ','واپس','اسکور','حکم','حکم چنو','⚠️ ٹیسٹ میں خالی جگہ بوٹ بھرتے ہیں؛ اصل آن لائن کے لیے بوٹ سرور + پرہام کی منظوری چاہیے۔','یہ پینل صرف ایڈمن و مالک کے لیے ہے۔ اصل میں رسائی Telegram ID سے سرور پر جانچی جاتی ہے۔','👤 عام صارف','🛡️ ایڈمن','👑 مالک','سکے دو','لگاؤ','صارف لیول','روزانہ آفر %','بدلنے کا آئٹم','نئی قیمت','قیمت لگاؤ','دکان میں دکھاؤ','🚫 چھپا','✅ دکھ رہا','خرید و قیمت ری سیٹ','نیا آئٹم شامل کرو','آئٹم حذف کرو','نام','قیمت','قسم','ایڈمن','ایڈمن شامل کرو (ID)','حذف','اعداد'],
ps:['🧪 ازمېښتي پلورنځی — لا په بوټ کې نشته. سکې جعلي دي؛ واخله او وازموینه.','پلورنځی','په لوبو او ورځني انعام سکې وګټه. اخیستل شوي شیان دلته په پروفایل ښکاري.','توکی ولټوه…','ډیفالټ ترتیب','تر ټولو ارزانه','تر ټولو ګران','یوازې زما','+1000 ازمېښتي سکې','زما کچه','کچه لوړه کړه','🎮 آنلاین سیالي لوبې','🕹️ آفلاین لوبې (یو کس)','ټول','د نن وړاندیز','واخله','فعال کړه','غیرفعال کړه','ټول ستا دي','کچه پکار ده','څه ونه موندل شول 😅','د پروفایل مخکتنه — چې کاروې دلته ښکاري','نور ستا پروفایل داسې ویني','🌙 تیاره','☀️ روښانه','👑 د ادمین او مالک پینل','لوبېږه','🎲 ډایس واچوه','ستا وار دی','د سیال وار…','🎉 وګټلې!','وبایللې 😅','لوبغاړي','لوبه پیل کړه','خونه جوړه کړه','خونې ته ننوځه','لوبغاړو ته انتظار… (په ازمېښت کې بوټونه)','د خونې کوډ','بېرته','نمرې','حکم','حکم وټاکه','⚠️ په ازمېښت کې بوټونه تش ځایونه ډکوي؛ رښتینی آنلاین د بوټ سرور + د پرهام تایید غواړي.','دا پینل یوازې ادمین او مالک لپاره دی. په رښتینې نسخه کې لاسرسی په سرور کې د Telegram ID په واسطه کتل کېږي.','👤 عادي کارن','🛡️ ادمین','👑 مالک','سکې ورکړه','پلي کړه','د کارن کچه','ورځنی وړاندیز %','د سمون توکی','نوې بیه','بیه وټاکه','په پلورنځي کې ښکاره کړه','🚫 پټ دی','✅ ښکاري','پېرود او بیې بیا تنظیم کړه','نوی توکی زیات کړه','توکی ړنګ کړه','نوم','بیه','کټګوري','ادمینان','ادمین زیات کړه (ID)','ړنګ کړه','شمېرې'],
ku:['🧪 دوکانا تاقیکردنەوە — هێشتا لە بۆت نییە. دراوەکان ساختەن؛ بکڕە و تاقی بکەرەوە.','دوکان','بە یاری و خەڵاتی ڕۆژانە دراو بەدەست بهێنە. هەر شتێک بکڕیت لێرە لە پرۆفایل دەردەکەوێت.','گەڕان بەدوای شت…','ڕیزبەندی بنەڕەتی','هەرزانترین','گرانترین','تەنها هی من','+1000 دراوی تاقیکردنەوە','ئاستی من','بەرزی بکەرەوە','🎮 یارییە ڕکابەرییە ئۆنلاینەکان','🕹️ یاری ئۆفلاین (تاک)','هەموو','پێشنیاری ئەمڕۆ','بکڕە','چالاک بکە','ناچالاک بکە','هەمووی هی تۆیە','ئاست پێویستە','هیچ نەدۆزرایەوە 😅','پێشبینینی پرۆفایل — ئەوەی بەکاری دەهێنیت لێرە دەردەکەوێت','کەسانی تر پرۆفایلەکەت وا دەبینن','🌙 تاریک','☀️ ڕووناک','👑 پانێڵی ئەدمین و خاوەن','یاری بکە','🎲 زار بهاوێژە','نۆرەی تۆیە','نۆرەی ڕکابەرە…','🎉 بردییەوە!','دۆڕاندت 😅','یاریزان','یاری دەستپێبکە','ژوور دروست بکە','بچۆ ژوور','چاوەڕوانی یاریزانان… (لە تاقیکردنەوە بۆتەکان)','کۆدی ژوور','گەڕانەوە','نمرە','حوکم','حوکم هەڵبژێرە','⚠️ لە تاقیکردنەوە بۆتەکان شوێنە بەتاڵەکان پڕ دەکەنەوە؛ ئۆنلاینی ڕاستەقینە سێرڤەری بۆت + ڕەزامەندی پەرهام دەوێت.','ئەم پانێڵە تەنها بۆ ئەدمین و خاوەنە. لە وەشانی ڕاستەقینە دەستڕاگەیشتن بە IDی تێلێگرام لە سێرڤەر دەپشکنرێت.','👤 بەکارهێنەری ئاسایی','🛡️ ئەدمین','👑 خاوەن','دراو بدە','جێبەجێ بکە','ئاستی بەکارهێنەر','پێشنیاری ڕۆژانە %','شت بۆ دەستکاری','نرخی نوێ','نرخ دابنێ','لە دوکان پیشان بدە','🚫 شاراوەیە','✅ دەردەکەوێت','کڕین و نرخەکان سفر بکەرەوە','شتی نوێ زیاد بکە','شت بسڕەوە','ناو','نرخ','پۆل','ئەدمینەکان','ئەدمین زیاد بکە (ID)','بسڕەوە','ئامار'],
az:['🧪 Test mağaza — hələ botda deyil. Pullar saxtadır; al və test et.','Mağaza','Oynayaraq və gündəlik mükafatla pul qazan. Aldığın hər şey profilində burada görünür.','Məhsul axtar…','Standart sıra','Ən ucuz','Ən baha','Yalnız mənimkilər','+1000 test pulu','Səviyyəm','Yüksəlt','🎮 Onlayn rəqabət oyunları','🕹️ Oflayn oyunlar (tək nəfərlik)','Hamısı','Günün təklifi','Al','Tax','Çıxar','Hamısı sənindir','Lazım səviyyə','Tapılmadı 😅','Profil önbaxışı — istifadə etdiyin burada görünür','Başqaları profilini belə görür','🌙 Tünd','☀️ Açıq','👑 Admin və sahib paneli','Oyna','🎲 Zər at','Növbə səndədir','Rəqibin növbəsi…','🎉 Qazandın!','Uduzdun 😅','oyunçu','Oyuna başla','Otaq yarat','Otağa gir','Oyunçular gözlənilir… (testdə botlar)','Otaq kodu','Geri','Xal','Kozır','Kozırı seç','⚠️ Testdə boş yerləri botlar doldurur; əsl onlayn bot serveri + Parham təsdiqi istəyir.','Bu panel yalnız admin və sahib üçündür. Əsl versiyada giriş Telegram ID ilə serverdə yoxlanılır.','👤 Adi istifadəçi','🛡️ Admin','👑 Sahib','Pul ver','Tətbiq et','İstifadəçi səviyyəsi','Gündəlik təklif %','Redaktə məhsulu','Yeni qiymət','Qiyməti yaz','Mağazada göstər','🚫 Gizlidir','✅ Görünür','Alış və qiymətləri sıfırla','Yeni məhsul əlavə et','Məhsulu sil','Ad','Qiymət','Kateqoriya','Adminlər','Admin əlavə et (ID)','Sil','Statistika'],
uz:['🧪 Test doʻkon — hali botda emas. Tangalar soxta; sotib ol va test qil.','Doʻkon','Oʻynab va kunlik mukofot bilan tanga yigʻ. Sotib olganing profilda shu yerda koʻrinadi.','Mahsulot qidir…','Standart tartib','Eng arzon','Eng qimmat','Faqat menikilar','+1000 test tanga','Darajam','Koʻtar','🎮 Onlayn raqobat oʻyinlari','🕹️ Oflayn oʻyinlar (bir kishi)','Hammasi','Kun taklifi','Sotib ol','Taq','Yech','Hammasi seniki','Kerak daraja','Topilmadi 😅','Profil koʻrinishi — ishlatganing shu yerda','Boshqalar profilingni shunday koʻradi','🌙 Qorongʻi','☀️ Yorugʻ','👑 Admin va egasi paneli','Oʻyna','🎲 Zar tashla','Navbat sende','Raqib navbati…','🎉 Yutding!','Yutqazding 😅','oʻyinchi','Oʻyinni boshla','Xona yarat','Xonaga kir','Oʻyinchilar kutilmoqda… (testda botlar)','Xona kodi','Orqaga','Hisob','Kozir','Kozirni tanla','⚠️ Testda boʻsh joylarni botlar toʻldiradi; haqiqiy onlayn bot serveri + Parham ruxsati kerak.','Bu panel faqat admin va egasi uchun. Haqiqiy versiyada kirish Telegram ID bilan serverda tekshiriladi.','👤 Oddiy foydalanuvchi','🛡️ Admin','👑 Egasi','Tanga ber','Qoʻllash','Foydalanuvchi darajasi','Kun taklifi %','Tahrir mahsuloti','Yangi narx','Narxni yoz','Doʻkonda koʻrsat','🚫 Yashirin','✅ Koʻrinadi','Xarid va narxlarni nol qilish','Yangi mahsulot qoʻsh','Mahsulotni oʻchir','Nom','Narx','Kategoriya','Adminlar','Admin qoʻsh (ID)','Oʻchir','Statistika'],
kk:['🧪 Тест дүкен — әлі ботта емес. Монеталар жалған; сатып ал да тексер.','Дүкен','Ойнап және күнделікті сыйлықпен монета жина. Сатып алғаның профилде осында көрінеді.','Тауар іздеу…','Әдепкі рет','Ең арзан','Ең қымбат','Тек менікі','+1000 тест монета','Деңгейім','Көтеру','🎮 Онлайн жарыс ойындары','🕹️ Офлайн ойындар (бір ойыншы)','Барлығы','Күн ұсынысы','Сатып алу','Кию','Шешу','Барлығы сенікі','Қажет деңгей','Табылмады 😅','Профиль алдын ала көру — қолданғаның осында','Басқалар профиліңді осылай көреді','🌙 Қараңғы','☀️ Жарық','👑 Әкімші және иесі панелі','Ойнау','🎲 Текше лақтыру','Сенің кезегің','Қарсылас кезегі…','🎉 Жеңдің!','Ұтылдың 😅','ойыншы','Ойынды бастау','Бөлме құру','Бөлмеге кіру','Ойыншылар күтілуде… (тестте боттар)','Бөлме коды','Артқа','Ұпай','Козырь','Козырь таңда','⚠️ Тестте бос орындарды боттар толтырады; нағыз онлайн бот сервері + Пархам рұқсаты керек.','Бұл панель тек әкімші мен иесі үшін. Нақты нұсқада кіру Telegram ID арқылы серверде тексеріледі.','👤 Қарапайым пайдаланушы','🛡️ Әкімші','👑 Иесі','Монета беру','Қолдану','Пайдаланушы деңгейі','Күн ұсынысы %','Өңдеу тауары','Жаңа баға','Бағаны жазу','Дүкенде көрсету','🚫 Жасырын','✅ Көрінеді','Сатып алу мен бағаны нөлдеу','Жаңа тауар қосу','Тауарды жою','Атауы','Бағасы','Санат','Әкімшілер','Әкімші қосу (ID)','Жою','Статистика']};
const CATKEYS=['profile','frame','glow','name','theme','bg','badge','avatar','pet','effect','bundle','boost'];
const CATS_I18N={
fa:['عکس پروفایل','قاب آواتار','درخشش کارت','استایل اسم','رنگ برنامه','پس‌زمینه‌ی کارت','لقب','آواتار ویژه','حیوان همراه','افکت ورود','پک‌های ویژه','تقویتی و مصرفی'],
en:['Profile pictures','Avatar frames','Card glow','Name styles','App themes','Card backgrounds','Titles','Special avatars','Pets','Entrance effects','Bundles','Boosts'],
ar:['صور الملف','إطارات الصورة','توهج البطاقة','أنماط الاسم','ألوان التطبيق','خلفيات البطاقة','الألقاب','أفاتار خاص','حيوانات أليفة','تأثيرات الدخول','حزم خاصة','معززات'],
tr:['Profil resimleri','Avatar çerçeveleri','Kart parlaması','İsim stilleri','Uygulama temaları','Kart arka planları','Unvanlar','Özel avatarlar','Evcil hayvanlar','Giriş efektleri','Paketler','Güçlendiriciler'],
ru:['Фото профиля','Рамки аватара','Свечение карточки','Стили имени','Темы приложения','Фоны карточки','Титулы','Особые аватары','Питомцы','Эффекты входа','Наборы','Бусты'],
de:['Profilbilder','Avatarrahmen','Kartenglühen','Namensstile','App-Themen','Kartenhintergründe','Titel','Spezial-Avatare','Haustiere','Eintrittseffekte','Pakete','Boosts'],
fr:['Photos de profil','Cadres avatar','Lueur carte','Styles de nom','Thèmes','Fonds de carte','Titres','Avatars spéciaux','Animaux','Effets d’entrée','Packs','Boosts'],
es:['Fotos de perfil','Marcos de avatar','Brillo de tarjeta','Estilos de nombre','Temas','Fondos de tarjeta','Títulos','Avatares especiales','Mascotas','Efectos de entrada','Paquetes','Mejoras'],
it:['Foto profilo','Cornici avatar','Bagliore carta','Stili nome','Temi app','Sfondi carta','Titoli','Avatar speciali','Animali','Effetti ingresso','Pacchetti','Potenziamenti'],
pt:['Fotos de perfil','Molduras de avatar','Brilho do cartão','Estilos de nome','Temas','Fundos de cartão','Títulos','Avatares especiais','Animais','Efeitos de entrada','Pacotes','Impulsos'],
hi:['प्रोफ़ाइल फ़ोटो','अवतार फ़्रेम','कार्ड चमक','नाम स्टाइल','ऐप थीम','कार्ड पृष्ठभूमि','उपाधि','विशेष अवतार','पालतू','प्रवेश प्रभाव','पैक','बूस्ट'],
zh:['头像图片','头像框','卡片光效','名字样式','应用主题','卡片背景','称号','特殊头像','宠物','入场特效','礼包','增益'],
ja:['プロフィール写真','アバター枠','カード発光','名前スタイル','アプリテーマ','カード背景','称号','特別アバター','ペット','入場エフェクト','パック','ブースト'],
ko:['프로필 사진','아바타 프레임','카드 글로우','이름 스타일','앱 테마','카드 배경','칭호','특별 아바타','펫','입장 효과','번들','부스트'],
ur:['پروفائل تصویریں','اوتار فریم','کارڈ چمک','نام اسٹائل','ایپ تھیم','کارڈ پس منظر','لقب','خاص اوتار','پالتو','داخلہ اثرات','پیک','بوسٹ'],
ps:['د پروفایل انځورونه','د اوتار چوکاټونه','د کارت ځلا','د نوم سټایلونه','د اپلیکیشن تمونه','د کارت شالیدونه','لقبونه','ځانګړي اوتارونه','څاروي','د ننوتلو اغېزې','پکونه','بوسټونه'],
ku:['وێنەی پرۆفایل','چوارچێوەی ئاڤاتار','درەوشانەوەی کارت','شێوازی ناو','تێمای بەرنامە','پاشبنەمای کارت','نازناو','ئاڤاتاری تایبەت','ئاژەڵی ماڵی','کاریگەری چوونەژوور','پاکێجەکان','بەهێزکەرەکان'],
az:['Profil şəkilləri','Avatar çərçivələri','Kart parıltısı','Ad üslubları','Tətbiq temaları','Kart fonları','Titullar','Xüsusi avatarlar','Ev heyvanları','Giriş effektləri','Paketlər','Gücləndiricilər'],
uz:['Profil rasmlari','Avatar ramkalari','Karta porlashi','Nom uslublari','Ilova mavzulari','Karta fonlari','Unvonlar','Maxsus avatarlar','Uy hayvonlari','Kirish effektlari','Paketlar','Kuchaytirgichlar'],
kk:['Профиль суреттері','Аватар жақтаулары','Карта жарқылы','Атау стильдері','Қолданба тақырыптары','Карта фондары','Атақтар','Арнайы аватарлар','Үй жануарлары','Кіру әсерлері','Жинақтар','Күшейткіштер']};
const RAR_I18N={fa:['معمولی','کمیاب','حماسی','افسانه‌ای'],en:['Common','Rare','Epic','Legendary'],ar:['عادي','نادر','ملحمي','أسطوري'],tr:['Sıradan','Nadir','Destansı','Efsanevi'],ru:['Обычный','Редкий','Эпический','Легендарный'],de:['Gewöhnlich','Selten','Episch','Legendär'],fr:['Commun','Rare','Épique','Légendaire'],es:['Común','Raro','Épico','Legendario'],it:['Comune','Raro','Epico','Leggendario'],pt:['Comum','Raro','Épico','Lendário'],hi:['सामान्य','दुर्लभ','महाकाव्य','पौराणिक'],zh:['普通','稀有','史诗','传说'],ja:['通常','レア','エピック','レジェンダリー'],ko:['일반','희귀','영웅','전설'],ur:['عام','نایاب','شاندار','افسانوی'],ps:['عادي','نایاب','حماسي','افسانوي'],ku:['ئاسایی','دەگمەن','ئەفسانەیی','ئەفسانەیی گەورە'],az:['Adi','Nadir','Epik','Əfsanəvi'],uz:['Oddiy','Nodir','Epik','Afsonaviy'],kk:['Қарапайым','Сирек','Эпикалық','Аңыз']};
const RTL=['fa','ar','ur','ps','ku'];
const L2={
fa:{daily:'🎁 جایزه‌ی روزانه',streak:'روز پشت سر هم',claim:'بگیر',claimed:'امروز گرفتی ✅',wheel:'🎡 گردونه‌ی شانس',spin:'بچرخون',spun:'امروز چرخوندی ✅',lb:'🏆 جدول رتبه‌بندی',byCoins:'سکه',byXP:'XP',byWins:'برد',you:'تو',gift:'🎁 هدیه دادن',giftUser:'نام کاربری گیرنده…',giftCoins:'مقدار سکه',sendGift:'بفرست',giftItem:'هدیه‌ی آیتم',code:'🎟️ کد هدیه',codePh:'کد هدیه رو وارد کن…',redeem:'فعال کن',genCode:'ساخت کد هدیه (ادمین)',limited:'⏳ آیتم‌های محدود',stock:'موجودی',left:'تا پایان',soldOut:'تموم شد',auction:'🔨 حراج',curBid:'پیشنهاد فعلی',bid:'پیشنهاد +۱۰',highest:'بالاترین پیشنهاد مال توئه',outbid:'یکی بیشتر پیشنهاد داد!',aucWin:'حراج رو بردی 🎉',aucLose:'حراج تموم شد، برنده نشدی',ach:'🏅 دستاوردها',hist:'🧾 تاریخچه‌ی خرید',clearHist:'پاک کن',noHist:'هنوز خریدی نداری',fav:'❤️ علاقه‌مندی‌ها',cart:'🛒 سبد خرید',checkout:'خرید همه',total:'جمع',empty:'خالیه',ref:'👥 دعوت از دوست',refDesc:'لینکت رو بفرست؛ هر دوستی عضو بشه ۲۰۰ سکه می‌گیری (تستی)',copy:'کپی لینک',copied:'کپی شد ✅',refJoined:'دوستم عضو شد (تستی) +۲۰۰',resetDaily:'ریست روزانه/گردونه (ادمین)',achUnlock:'دستاورد باز شد!'},
en:{daily:'🎁 Daily reward',streak:'day streak',claim:'Claim',claimed:'Claimed today ✅',wheel:'🎡 Lucky wheel',spin:'Spin',spun:'Spun today ✅',lb:'🏆 Leaderboard',byCoins:'Coins',byXP:'XP',byWins:'Wins',you:'You',gift:'🎁 Send a gift',giftUser:'Recipient username…',giftCoins:'Coin amount',sendGift:'Send',giftItem:'Gift an item',code:'🎟️ Gift code',codePh:'Enter gift code…',redeem:'Redeem',genCode:'Generate code (admin)',limited:'⏳ Limited items',stock:'Stock',left:'left',soldOut:'Sold out',auction:'🔨 Auction',curBid:'Current bid',bid:'Bid +10',highest:'You are the highest bidder',outbid:'Someone outbid you!',aucWin:'You won the auction 🎉',aucLose:'Auction ended, you did not win',ach:'🏅 Achievements',hist:'🧾 Purchase history',clearHist:'Clear',noHist:'No purchases yet',fav:'❤️ Favorites',cart:'🛒 Cart',checkout:'Buy all',total:'Total',empty:'Empty',ref:'👥 Invite friends',refDesc:'Share your link; each friend who joins gives you 200 coins (test)',copy:'Copy link',copied:'Copied ✅',refJoined:'Friend joined (test) +200',resetDaily:'Reset daily/wheel (admin)',achUnlock:'Achievement unlocked!'}};
const THEMES=(window.NOIR_UI&&window.NOIR_UI.THEMES)||{};
const PF_ART={
'pf-game-neon':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><path d="M50 10C29 10 22 32 25 56l4 14h7l-3-22c0-14 7-22 17-22s17 8 17 22l-3 22h7l4-14c3-24-4-46-25-46z" fill="#172554"/><ellipse cx="50" cy="47" rx="19" ry="21" fill="#e9dcc9"/><path d="M31 40c2-11 9-16 19-16s17 5 19 16c-6-5-12-7-19-7s-13 2-19 7z" fill="#0d0a16"/><circle cx="42" cy="47" r="2.8" fill="#0ea5e9"/><circle cx="58" cy="47" r="2.8" fill="#0ea5e9"/><path d="M43 57q7 5 14 0" stroke="#5b3d33" stroke-width="2.6" fill="none" stroke-linecap="round"/><path d="M29 48a21 21 0 0 1 42 0" stroke="#0f172a" stroke-width="6" fill="none"/><rect x="24" y="44" width="11" height="18" rx="5" fill="#22d3ee"/><rect x="65" y="44" width="11" height="18" rx="5" fill="#22d3ee"/><path d="M70 62q0 8-11 9" stroke="#0f172a" stroke-width="3.4" fill="none" stroke-linecap="round"/><circle cx="57" cy="71" r="3" fill="#22d3ee"/>',
'pf-game-arcade':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><rect x="27" y="12" width="46" height="60" rx="8" fill="#7c2d12"/><rect x="32" y="17" width="36" height="30" rx="5" fill="#0f172a"/><circle cx="43" cy="30" r="3.4" fill="#3fe0b5"/><circle cx="57" cy="30" r="3.4" fill="#3fe0b5"/><path d="M42 40h16" stroke="#3fe0b5" stroke-width="3" stroke-linecap="round" stroke-dasharray="4 3"/><circle cx="40" cy="58" r="4" fill="#e11d48"/><circle cx="54" cy="58" r="4" fill="#facc15"/><circle cx="66" cy="58" r="3" fill="#38bdf8"/><path d="M36 72v-8" stroke="#e5e7eb" stroke-width="3.4" stroke-linecap="round"/><circle cx="36" cy="61" r="4.4" fill="#e11d48"/>',
'pf-game-champ':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><path d="M30 22h40v10c0 14-8 24-20 24S30 46 30 32z" fill="#ffb648"/><path d="M30 26c-9-2-13 3-11 9 2 7 8 9 14 8M70 26c9-2 13 3 11 9-2 7-8 9-14 8" stroke="#ffb648" stroke-width="5" fill="none"/><path d="M50 30l3.2 6.6 7.3 1-5.3 5.1 1.3 7.2L50 46.4l-6.5 3.5 1.3-7.2-5.3-5.1 7.3-1z" fill="#fff3d6"/><rect x="45" y="56" width="10" height="9" fill="#c77f12"/><rect x="36" y="65" width="28" height="7" rx="2" fill="#8a5a08"/><circle cx="42" cy="38" r="2.2" fill="#5b3d08"/><circle cx="58" cy="38" r="2.2" fill="#5b3d08"/>',
'pf-game-headset':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><ellipse cx="50" cy="47" rx="19" ry="21" fill="#f2cba3"/><path d="M30 42c0-15 8-24 20-24s20 9 20 24c-6-7-12-9-20-9s-14 2-20 9z" fill="#241033"/><circle cx="42" cy="46" r="2.6" fill="#241008"/><circle cx="58" cy="46" r="2.6" fill="#241008"/><path d="M43 57q7 5 14 0" stroke="#241008" stroke-width="2.6" fill="none" stroke-linecap="round"/><path d="M29 48a21 21 0 0 1 42 0" stroke="#1f1030" stroke-width="6" fill="none"/><rect x="24" y="44" width="11" height="18" rx="5" fill="#e879f9"/><rect x="65" y="44" width="11" height="18" rx="5" fill="#22d3ee"/><path d="M70 62q0 8-11 9" stroke="#1f1030" stroke-width="3.4" fill="none" stroke-linecap="round"/><circle cx="57" cy="71" r="3" fill="#e879f9"/>',
'pf-game-pixel':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><path d="M32 70V34h6v-8h8v-6h8v6h8v8h6v36h-8v-8h-6v8h-8v-8h-6v8z" fill="#16a34a"/><rect x="38" y="38" width="24" height="16" fill="#dcfce7"/><circle cx="50" cy="46" r="6" fill="#14532d"/><circle cx="52" cy="44" r="2" fill="#fff"/><path d="M38 62h24v6H38z" fill="#052e16"/><path d="M41 62l3 6 3-6 3 6 3-6 3 6 3-6" fill="#fff"/>',
'pf-barbie-pink':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><path d="M50 14C29 14 24 34 26 58l3 22h8l-2-26c0-13 6-20 15-20s15 7 15 20l-2 26h8l3-22c2-24-3-44-24-44z" fill="#f7d774"/><ellipse cx="50" cy="47" rx="19" ry="21" fill="#ffe3ec"/><path d="M37 45q5-5 10 0M53 45q5-5 10 0" stroke="#2a1220" stroke-width="3" fill="none" stroke-linecap="round"/><path d="M36 44l-3-3M64 44l3-3" stroke="#2a1220" stroke-width="2.2" stroke-linecap="round"/><ellipse cx="37" cy="54" rx="4" ry="2.4" fill="#ff9db8" opacity=".75"/><ellipse cx="63" cy="54" rx="4" ry="2.4" fill="#ff9db8" opacity=".75"/><path d="M45 58q5-3 10 0q-5 5-10 0z" fill="#e05a8a"/><path d="M66 20l-13.65 -7.3500000000000005v14.700000000000001zM66 20l13.65 -7.3500000000000005v14.700000000000001z" fill="#ff5c9e"/><circle cx="66" cy="20" r="3.7800000000000002" fill="#d93a74"/>',
'pf-barbie-bow':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><path d="M50 14C29 14 24 34 26 58l3 22h8l-2-26c0-13 6-20 15-20s15 7 15 20l-2 26h8l3-22c2-24-3-44-24-44z" fill="#6b3a2a"/><ellipse cx="50" cy="47" rx="19" ry="21" fill="#ffe3ec"/><path d="M37 45q5-5 10 0M53 45q5-5 10 0" stroke="#2a1220" stroke-width="3" fill="none" stroke-linecap="round"/><path d="M36 44l-3-3M64 44l3-3" stroke="#2a1220" stroke-width="2.2" stroke-linecap="round"/><ellipse cx="37" cy="54" rx="4" ry="2.4" fill="#ff9db8" opacity=".75"/><ellipse cx="63" cy="54" rx="4" ry="2.4" fill="#ff9db8" opacity=".75"/><path d="M45 58q5-3 10 0q-5 5-10 0z" fill="#e05a8a"/><path d="M50 16l-17.55 -9.450000000000001v18.900000000000002zM50 16l17.55 -9.450000000000001v18.900000000000002z" fill="#ff8fb8"/><circle cx="50" cy="16" r="4.86" fill="#d93a74"/>',
'pf-barbie-princess':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><path d="M50 14C29 14 24 34 26 58l3 22h8l-2-26c0-13 6-20 15-20s15 7 15 20l-2 26h8l3-22c2-24-3-44-24-44z" fill="#f7d774"/><ellipse cx="50" cy="47" rx="19" ry="21" fill="#ffe3ec"/><path d="M37 45q5-5 10 0M53 45q5-5 10 0" stroke="#2a1220" stroke-width="3" fill="none" stroke-linecap="round"/><path d="M36 44l-3-3M64 44l3-3" stroke="#2a1220" stroke-width="2.2" stroke-linecap="round"/><ellipse cx="37" cy="54" rx="4" ry="2.4" fill="#ff9db8" opacity=".75"/><ellipse cx="63" cy="54" rx="4" ry="2.4" fill="#ff9db8" opacity=".75"/><path d="M45 58q5-3 10 0q-5 5-10 0z" fill="#e05a8a"/><path d="M36 24l4-13 7 8 3-11 3 11 7-8 4 13z" fill="#ffb648"/><circle cx="50" cy="19" r="3" fill="#ff5c9e"/><circle cx="40" cy="21" r="2" fill="#7dd3fc"/><circle cx="60" cy="21" r="2" fill="#7dd3fc"/><path d="M38 72q12 8 24 0l3 10H35z" fill="#ff8fb8"/>',
'pf-barbie-blossom':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><path d="M50 14C29 14 24 34 26 58l3 22h8l-2-26c0-13 6-20 15-20s15 7 15 20l-2 26h8l3-22c2-24-3-44-24-44z" fill="#2a1220"/><ellipse cx="50" cy="47" rx="19" ry="21" fill="#ffe9f0"/><path d="M37 45q5-5 10 0M53 45q5-5 10 0" stroke="#2a1220" stroke-width="3" fill="none" stroke-linecap="round"/><path d="M36 44l-3-3M64 44l3-3" stroke="#2a1220" stroke-width="2.2" stroke-linecap="round"/><ellipse cx="37" cy="54" rx="4" ry="2.4" fill="#ff9db8" opacity=".75"/><ellipse cx="63" cy="54" rx="4" ry="2.4" fill="#ff9db8" opacity=".75"/><path d="M45 58q5-3 10 0q-5 5-10 0z" fill="#e05a8a"/><g fill="#ffb7d5"><circle cx="30" cy="22" r="3.4"/><circle cx="26" cy="27" r="3.4"/><circle cx="34" cy="27" r="3.4"/><circle cx="30" cy="30" r="3.4"/></g><circle cx="30" cy="26" r="2" fill="#ffd98a"/><g fill="#ffb7d5"><circle cx="68" cy="18" r="3.4"/><circle cx="64" cy="23" r="3.4"/><circle cx="72" cy="23" r="3.4"/><circle cx="68" cy="26" r="3.4"/></g><circle cx="68" cy="22" r="2" fill="#ffd98a"/><g fill="#ffb7d5"><circle cx="73" cy="34" r="3.4"/><circle cx="69" cy="39" r="3.4"/><circle cx="77" cy="39" r="3.4"/><circle cx="73" cy="42" r="3.4"/></g><circle cx="73" cy="38" r="2" fill="#ffd98a"/>',
'pf-barbie-butterfly':'<ellipse cx="20" cy="34" rx="15" ry="10" fill="#c084fc" opacity=".85" transform="rotate(-28 20 34)"/><ellipse cx="80" cy="34" rx="15" ry="10" fill="#f472b6" opacity=".85" transform="rotate(28 80 34)"/><ellipse cx="24" cy="56" rx="11" ry="8" fill="#f472b6" opacity=".7" transform="rotate(24 24 56)"/><ellipse cx="76" cy="56" rx="11" ry="8" fill="#c084fc" opacity=".7" transform="rotate(-24 76 56)"/><path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><path d="M50 14C29 14 24 34 26 58l3 22h8l-2-26c0-13 6-20 15-20s15 7 15 20l-2 26h8l3-22c2-24-3-44-24-44z" fill="#4c1d95"/><ellipse cx="50" cy="47" rx="19" ry="21" fill="#ffe9f0"/><path d="M37 45q5-5 10 0M53 45q5-5 10 0" stroke="#2a1220" stroke-width="3" fill="none" stroke-linecap="round"/><path d="M36 44l-3-3M64 44l3-3" stroke="#2a1220" stroke-width="2.2" stroke-linecap="round"/><ellipse cx="37" cy="54" rx="4" ry="2.4" fill="#ff9db8" opacity=".75"/><ellipse cx="63" cy="54" rx="4" ry="2.4" fill="#ff9db8" opacity=".75"/><path d="M45 58q5-3 10 0q-5 5-10 0z" fill="#e05a8a"/><path d="M44 18q-6-10-13-11M56 18q6-10 13-11" stroke="#2a1220" stroke-width="2.6" fill="none" stroke-linecap="round"/><circle cx="30" cy="7" r="3" fill="#ff8fb8"/><circle cx="70" cy="7" r="3" fill="#ff8fb8"/>',
'pf-barbie-nails':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><circle cx="28" cy="22" r="11" fill="#ff7ab8"/><circle cx="72" cy="22" r="11" fill="#ff7ab8"/><path d="M50 14C29 14 24 34 26 58l3 22h8l-2-26c0-13 6-20 15-20s15 7 15 20l-2 26h8l3-22c2-24-3-44-24-44z" fill="#ff7ab8"/><ellipse cx="50" cy="47" rx="19" ry="21" fill="#ffe3ec"/><path d="M37 45q5-5 10 0M53 45q5-5 10 0" stroke="#2a1220" stroke-width="3" fill="none" stroke-linecap="round"/><path d="M36 44l-3-3M64 44l3-3" stroke="#2a1220" stroke-width="2.2" stroke-linecap="round"/><ellipse cx="37" cy="54" rx="4" ry="2.4" fill="#ff9db8" opacity=".75"/><ellipse cx="63" cy="54" rx="4" ry="2.4" fill="#ff9db8" opacity=".75"/><path d="M45 58q5-3 10 0q-5 5-10 0z" fill="#e05a8a"/><path d="M50 62c-6-5-13 1-8 7l8 6 8-6c5-6-2-12-8-7z" fill="#ff2e7e"/>',
'pf-movie-joker':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><ellipse cx="50" cy="47" rx="20" ry="22" fill="#f4f4f5"/><path d="M29 44C27 24 38 13 50 13s23 11 21 31c-3-12-8-18-13-15 2-5-1-8-6-8-9 0-19 8-23 23z" fill="#1d7a3a"/><ellipse cx="42" cy="45" rx="5" ry="6" fill="#1f2937"/><ellipse cx="58" cy="45" rx="5" ry="6" fill="#1f2937"/><circle cx="42" cy="45" r="1.8" fill="#fff"/><circle cx="58" cy="45" r="1.8" fill="#fff"/><circle cx="50" cy="53" r="3" fill="#c81e3a"/><path d="M34 58q16 13 32 0q-3 11-16 11T34 58z" fill="#c81e3a"/><path d="M40 62q10 5 20 0" stroke="#fff" stroke-width="2.6" fill="none"/>',
'pf-movie-bat':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><path d="M31 36l-4-24 17 10zM69 36l4-24-17 10z" fill="#111827"/><path d="M50 16c15 0 22 12 22 28 0 10-3 18-8 22H36c-5-4-8-12-8-22 0-16 7-28 22-28z" fill="#111827"/><path d="M36 56h28c-1 8-6 13-14 13S37 64 36 56z" fill="#e9c39a"/><path d="M36 44l10 3-2 5-9-3zM64 44l-10 3 2 5 9-3z" fill="#fff"/><path d="M44 63q6-3 12 0" stroke="#5b3d33" stroke-width="2.6" fill="none" stroke-linecap="round"/>',
'pf-movie-spider':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><ellipse cx="50" cy="46" rx="21" ry="24" fill="#c81e2e"/><path d="M50 22v48M31 34q19 8 38 0M29 50q21 8 42 0M34 66q16 6 32 0M36 26q-6 22 2 42M64 26q6 22-2 42" stroke="#7f1d1d" stroke-width="1.8" fill="none"/><path d="M34 42q8-7 13 1q-1 9-8 10q-7-2-5-11zM66 42q-8-7-13 1q1 9 8 10q7-2 5-11z" fill="#fff" stroke="#111827" stroke-width="2.6"/>',
'pf-movie-iron':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><path d="M50 14c14 0 21 10 21 26 0 17-8 30-21 30S29 57 29 40c0-16 7-26 21-26z" fill="#b91c1c"/><path d="M50 22c10 0 15 7 15 18 0 13-6 23-15 23S35 53 35 40c0-11 5-18 15-18z" fill="#f5b942"/><path d="M37 42l11-2v5l-11 1zM63 42l-11-2v5l11 1z" fill="#bff3ff"/><path d="M43 58h14" stroke="#7c2d12" stroke-width="3.4" stroke-linecap="round"/><circle cx="50" cy="84" r="6" fill="#bff3ff"/><circle cx="50" cy="84" r="10" fill="none" stroke="#38bdf8" stroke-width="2" opacity=".6"/>',
'pf-movie-wizard':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><ellipse cx="50" cy="47" rx="19" ry="21" fill="#f2cba3"/><path d="M31 40c0-8 4-13 9-15l-4 21zM69 40c0-8-4-13-9-15l4 21z" fill="#3b2416"/><path d="M50 2l17 34H33z" fill="#312e81"/><ellipse cx="50" cy="38" rx="27" ry="6" fill="#1e1b4b"/><path d="M50 12l2 4 4 .6-3 2.8.8 4.2L50 21.4l-3.8 2.2.8-4.2-3-2.8 4-.6z" fill="#ffd98a"/><path d="M46 40l4 5-3 1 4 5" stroke="#c0563a" stroke-width="2.2" fill="none" stroke-linejoin="round"/><circle cx="42" cy="50" r="7" fill="none" stroke="#111827" stroke-width="2.6"/><circle cx="58" cy="50" r="7" fill="none" stroke="#111827" stroke-width="2.6"/><path d="M49 50h2" stroke="#111827" stroke-width="2.6"/><circle cx="42" cy="50" r="2.2" fill="#241008"/><circle cx="58" cy="50" r="2.2" fill="#241008"/><path d="M43 62q7 5 14 0" stroke="#241008" stroke-width="2.6" fill="none" stroke-linecap="round"/>',
'pf-movie-vader':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><path d="M50 8c17 0 26 13 26 32l4 26H20l4-26c0-19 9-32 26-32z" fill="#0a0a0c"/><path d="M50 20c11 0 17 8 17 20l2 16H31l2-16c0-12 6-20 17-20z" fill="#17171c"/><path d="M35 42l11 3-2 6-10-3zM65 42l-11 3 2 6 10-3z" fill="#3f3f46"/><path d="M50 46l7 14H43z" fill="#26262e"/><path d="M42 64h16M44 68h12" stroke="#52525b" stroke-width="2.6" stroke-linecap="round"/>',
'pf-movie-pirate':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><ellipse cx="50" cy="47" rx="19" ry="21" fill="#e0aa7e"/><path d="M33 52c0 14 7 22 17 22s17-8 17-22l-6 4c-3 3-7 4-11 4s-8-1-11-4z" fill="#2a1a12"/><path d="M22 34q28-16 56 0l-6 8q-22-9-44 0z" fill="#1c1005"/><path d="M34 30c0-9 7-14 16-14s16 5 16 14q-16-6-32 0z" fill="#2a1a12"/><circle cx="50" cy="23" r="4.4" fill="#f5ead6"/><circle cx="48.4" cy="22.4" r="1.1" fill="#1c1005"/><circle cx="51.6" cy="22.4" r="1.1" fill="#1c1005"/><path d="M33 38l26 12" stroke="#111827" stroke-width="3"/><circle cx="60" cy="46" r="6.4" fill="#111827"/><circle cx="41" cy="45" r="2.6" fill="#241008"/><circle cx="69" cy="58" r="3" fill="none" stroke="#ffb648" stroke-width="2.4"/><path d="M44 59q6 4 12 0" stroke="#f5ead6" stroke-width="2.6" fill="none" stroke-linecap="round"/>',
'pf-movie-agent':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#17171c"/><path d="M42 70h16l-8 22z" fill="#f4f4f5"/><path d="M50 72l-3 6 3 14 3-14z" fill="#7f1d1d"/><ellipse cx="50" cy="47" rx="19" ry="21" fill="#e9c39a"/><path d="M30 42c0-15 8-24 20-24s20 9 20 24c-6-8-12-10-20-10s-14 2-20 10z" fill="#17110c"/><rect x="31" y="43" width="16" height="10" rx="4" fill="#0a0a0c"/><rect x="53" y="43" width="16" height="10" rx="4" fill="#0a0a0c"/><path d="M47 46h6" stroke="#0a0a0c" stroke-width="3"/><path d="M34 45l7 5M56 45l7 5" stroke="#7dd3fc" stroke-width="2" opacity=".7"/><path d="M44 60q6 3 12 0" stroke="#5b3d33" stroke-width="2.6" fill="none" stroke-linecap="round"/>',
'pf-anime-ninja':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><ellipse cx="50" cy="47" rx="19" ry="21" fill="#f2cba3"/><path d="M29 44c0-16 9-26 21-26s21 10 21 26l-3 24H32z" fill="#1f2430"/><rect x="30" y="40" width="40" height="13" rx="6" fill="#f2cba3"/><path d="M30 34h40v9H30z" fill="#c81e2e"/><circle cx="50" cy="38.5" r="3.4" fill="#e5e7eb"/><path d="M70 36q12 2 14 12l-12-2z" fill="#c81e2e"/><path d="M36 46q5-4 10 0M54 46q5-4 10 0" stroke="#241008" stroke-width="3" fill="none" stroke-linecap="round"/>',
'pf-anime-catgirl':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><path d="M30 34l-4-22 19 11zM70 34l4-22-19 11z" fill="#ff7ab8"/><path d="M31 29l-2-12 11 7zM69 29l2-12-11 7z" fill="#ffd3e6"/><path d="M50 14C29 14 24 34 26 58l3 22h8l-2-26c0-13 6-20 15-20s15 7 15 20l-2 26h8l3-22c2-24-3-44-24-44z" fill="#ff9ec7"/><ellipse cx="50" cy="47" rx="19" ry="21" fill="#ffe9f0"/><path d="M37 45q5-5 10 0M53 45q5-5 10 0" stroke="#2a1220" stroke-width="3" fill="none" stroke-linecap="round"/><path d="M36 44l-3-3M64 44l3-3" stroke="#2a1220" stroke-width="2.2" stroke-linecap="round"/><ellipse cx="37" cy="54" rx="4" ry="2.4" fill="#ff9db8" opacity=".75"/><ellipse cx="63" cy="54" rx="4" ry="2.4" fill="#ff9db8" opacity=".75"/><path d="M47 57h6l-3 3.4z" fill="#e05a8a"/><path d="M28 52h9M29 58l8-2M72 52h-9M71 58l-8-2" stroke="#c9a0b4" stroke-width="1.8" stroke-linecap="round"/><circle cx="50" cy="72" r="5" fill="#ffb648"/><path d="M46 70h8" stroke="#8a5a08" stroke-width="2"/>',
'pf-mafia':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#101014"/><path d="M42 70h16l-8 22z" fill="#e8e4da"/><path d="M50 72l-3 6 3 14 3-14z" fill="#111827"/><circle cx="66" cy="82" r="3.4" fill="#c81e3a"/><ellipse cx="50" cy="47" rx="19" ry="21" fill="#e0aa7e"/><path d="M36 58q14 7 28 0l-2 7q-12 5-24 0z" fill="#241610"/><path d="M35 45q6-3 11 0M54 45q6-3 11 0" stroke="#241008" stroke-width="3.2" fill="none" stroke-linecap="round"/><circle cx="42" cy="49" r="2.4" fill="#241008"/><circle cx="58" cy="49" r="2.4" fill="#241008"/><ellipse cx="50" cy="34" rx="30" ry="7" fill="#17171c"/><path d="M34 34c0-11 6-17 16-17s16 6 16 17z" fill="#1f1f26"/><path d="M34 30h32v5H34z" fill="#7f1d1d"/>',
'pf-football':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#14532d"/><path d="M12 88h76v12H12z" fill="#f4f4f5" opacity=".9"/><ellipse cx="50" cy="47" rx="19" ry="21" fill="#c98a5a"/><path d="M30 42c0-15 8-24 20-24s20 9 20 24c-6-7-12-9-20-9s-14 2-20 9z" fill="#17110c"/><path d="M30 36h40v7H30z" fill="#f4f4f5"/><path d="M30 38.6h40" stroke="#16a34a" stroke-width="2.4"/><circle cx="42" cy="46" r="2.6" fill="#241008"/><circle cx="58" cy="46" r="2.6" fill="#241008"/><path d="M42 57q8 7 16 0" stroke="#241008" stroke-width="2.8" fill="none" stroke-linecap="round"/><circle cx="78" cy="80" r="13" fill="#f4f4f5"/><path d="M78 72l5 4-2 6h-6l-2-6z" fill="#17171c"/><path d="M78 72V65M83 76l7-2M81 82l5 6M75 82l-5 6M73 76l-7-2" stroke="#17171c" stroke-width="1.8"/>',
'pf-music-dj':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><ellipse cx="50" cy="47" rx="19" ry="21" fill="#8a5a3b"/><path d="M29 38a21 15 0 0 1 42 0z" fill="#1f1030"/><rect x="24" y="36" width="52" height="6" rx="3" fill="#e879f9"/><rect x="32" y="46" width="15" height="9" rx="4" fill="#0a0a0c"/><rect x="53" y="46" width="15" height="9" rx="4" fill="#0a0a0c"/><path d="M47 49h6" stroke="#0a0a0c" stroke-width="3"/><path d="M42 60q8 6 16 0" stroke="#fff" stroke-width="3" fill="none" stroke-linecap="round"/><path d="M29 48a21 21 0 0 1 42 0" stroke="#1f1030" stroke-width="6" fill="none"/><rect x="24" y="44" width="11" height="18" rx="5" fill="#ffb648"/><rect x="65" y="44" width="11" height="18" rx="5" fill="#ffb648"/><path d="M70 62q0 8-11 9" stroke="#1f1030" stroke-width="3.4" fill="none" stroke-linecap="round"/><circle cx="57" cy="71" r="3" fill="#ffb648"/><ellipse cx="84" cy="30" rx="4" ry="3" fill="#3fe0b5"/><path d="M88 30V16l9-3v13" stroke="#3fe0b5" stroke-width="2.6" fill="none"/><ellipse cx="93" cy="27" rx="4" ry="3" fill="#3fe0b5"/>',
'pf-shadow':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><path d="M50 10C29 10 22 34 25 56c1 10 8 15 25 15s24-5 25-15c3-22-4-46-25-46z" fill="#0a0812"/><ellipse cx="50" cy="49" rx="15" ry="17" fill="#171126"/><rect x="38" y="45" width="9" height="4" rx="2" fill="#ff2e4d"/><rect x="53" y="45" width="9" height="4" rx="2" fill="#ff2e4d"/><path d="M42 60q8 4 16 0" stroke="#4c1d95" stroke-width="2.6" fill="none" stroke-linecap="round"/>',
'pf-wolf':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><path d="M30 36l-5-22 20 12zM70 36l5-22-20 12z" fill="#334155"/><path d="M31 30l-3-12 12 7zM69 30l3-12-12 7z" fill="#94a3b8"/><ellipse cx="50" cy="46" rx="22" ry="21" fill="#64748b"/><path d="M36 56q14 16 28 0l-4 13q-10 6-20 0z" fill="#cbd5e1"/><ellipse cx="50" cy="60" rx="6" ry="4.4" fill="#111827"/><path d="M50 64v4M44 71q6 4 12 0" stroke="#334155" stroke-width="2.4" fill="none" stroke-linecap="round"/><circle cx="41" cy="43" r="3" fill="#fbbf24"/><circle cx="59" cy="43" r="3" fill="#fbbf24"/><path d="M34 36q7-4 13-1M66 36q-7-4-13-1" stroke="#334155" stroke-width="3" fill="none" stroke-linecap="round"/>',
'pf-dragon':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/><path d="M34 30C27 24 27 13 33 8c2 10 8 15 14 18zM66 30c7-6 7-17 1-22-2 10-8 15-14 18z" fill="#f5d9a8"/><ellipse cx="50" cy="47" rx="21" ry="22" fill="#b91c1c"/><path d="M35 58q15 13 30 0l-3 11q-12 6-24 0z" fill="#f0b48a"/><circle cx="43" cy="61" r="2.4" fill="#5b1a08"/><circle cx="57" cy="61" r="2.4" fill="#5b1a08"/><path d="M40 68l3 6 3-6M54 68l3 6 3-6" fill="#fff"/><circle cx="41" cy="44" r="3.2" fill="#fbbf24"/><circle cx="59" cy="44" r="3.2" fill="#fbbf24"/><circle cx="41" cy="44" r="1.4" fill="#111827"/><circle cx="59" cy="44" r="1.4" fill="#111827"/><path d="M33 36q8-5 15-2M67 36q-8-5-15-2" stroke="#7f1d1d" stroke-width="3.4" fill="none" stroke-linecap="round"/>',
'pf-king':'<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#140d24"/><path d="M34 70q16 10 32 0l6 14q-22 10-44 0z" fill="#2a1a4a"/><ellipse cx="50" cy="47" rx="19" ry="21" fill="#dfe6f2"/><path d="M34 56q16 12 32 0l-3 14q-13 7-26 0z" fill="#9aa7bd"/><path d="M34 30l2-17 9 10 5-15 5 15 9-10 2 17z" fill="#ffb648"/><circle cx="50" cy="24" r="3.2" fill="#38bdf8"/><rect x="37" y="44" width="10" height="4.4" rx="2.2" fill="#38bdf8"/><rect x="53" y="44" width="10" height="4.4" rx="2.2" fill="#38bdf8"/><path d="M44 59q6 3 12 0" stroke="#5b6b82" stroke-width="2.6" fill="none" stroke-linecap="round"/>',
};

/* Extra strings that only exist in the live version (fa/en; other RTL
   languages fall back to fa, the rest to en — same rule as the test's tt()). */
const XTR = {
  fa: {boughtOne: '✅ خریداری شده — فقط یکی برای هر نفر', onePer: 'فقط یکی برای هر نفر',
    openShop: 'رفتن به فروشگاه', langLabel: 'زبان برنامه', modeLabel: 'حالت نمایش',
    yourCode: 'کد دعوت تو', invited: 'دوست دعوت‌شده', enterRef: 'کد دعوت دوستت رو وارد کن…',
    achSummary: 'دستاوردهای بازشده', bidAmt: 'مبلغ پیشنهاد (سکه)', noAuction: 'الان حراجی فعال نیست.',
    highest: 'بالاترین پیشنهاد مال توئه', announcement: 'اعلان بالای فروشگاه',
    giftAmt: 'مبلغ کد هدیه (سکه)', limitedStock: 'موجودی محدود', limitedHours: 'مدت (روز)',
    setLimited: 'فعال‌کردن محدودیت', resetLimited: 'ریست موجودی محدود',
    customDesc: 'توضیح آیتم (اختیاری)', rarity: 'کمیابی', bought: 'خریده و فعال شد 🎉',
    equipped: 'فعال شد ✅', unequipped: 'برداشته شد', giftSent: 'هدیه فرستاده شد 🎁',
    redeemed: 'کد فعال شد 🎟️', refDone: 'کد دعوت ثبت شد 👥', bidDone: 'پیشنهادت ثبت شد 🔨',
    checkoutDone: 'خرید سبد انجام شد 🛒', saved: 'ذخیره شد ✅', fillFields: 'همه‌ی فیلدها رو پر کن ✏️',
    insufficient: 'سکه‌ت کافی نیست 😅', wheelWin: 'از گردونه بردی', dailyDone: 'جایزه‌ی روزانه رو گرفتی 🎁',
    hiddenNow: 'آیتم مخفی شد 🚫', visibleNow: 'آیتم نمایان شد ✅', codeMade: 'کد هدیه ساخته شد',
    wheelReady: 'گردونه‌ی شانس آماده‌ست 🎡', wheelDone: 'امروز گردونه رو چرخوندی ✅',
    dailyReady: 'جایزه‌ی روزانه‌ت آماده‌ست 🎁', dailyDoneToday: 'جایزه‌ی امروز رو گرفتی ✅',
    reward: 'جایزه', endsIn: 'تا پایان', stockLeft: 'موجودی باقی‌مانده', copyCode: 'کپی کد'},
  en: {boughtOne: '✅ Purchased — one per person', onePer: 'One per person',
    openShop: 'Open the shop', langLabel: 'App language', modeLabel: 'Display mode',
    yourCode: 'Your invite code', invited: 'friends invited', enterRef: 'Enter a friend’s invite code…',
    achSummary: 'Achievements unlocked', bidAmt: 'Bid amount (coins)', noAuction: 'No auction is running right now.',
    highest: 'You are the highest bidder', announcement: 'Shop announcement',
    giftAmt: 'Gift code amount (coins)', limitedStock: 'Limited stock', limitedHours: 'Duration (days)',
    setLimited: 'Set limited', resetLimited: 'Reset limited stock',
    customDesc: 'Item description (optional)', rarity: 'Rarity', bought: 'Purchased and equipped 🎉',
    equipped: 'Equipped ✅', unequipped: 'Unequipped', giftSent: 'Gift sent 🎁',
    redeemed: 'Code redeemed 🎟️', refDone: 'Invite code applied 👥', bidDone: 'Bid placed 🔨',
    checkoutDone: 'Cart purchased 🛒', saved: 'Saved ✅', fillFields: 'Fill in all fields ✏️',
    insufficient: 'Not enough coins 😅', wheelWin: 'You won from the wheel', dailyDone: 'Daily reward claimed 🎁',
    hiddenNow: 'Item hidden 🚫', visibleNow: 'Item visible ✅', codeMade: 'Gift code created',
    wheelReady: 'The lucky wheel is ready 🎡', wheelDone: 'You already spun today ✅',
    dailyReady: 'Your daily reward is ready 🎁', dailyDoneToday: 'Daily reward claimed ✅',
    reward: 'Reward', endsIn: 'ends in', stockLeft: 'Stock left', copyCode: 'Copy code'},
};

/* ------------------------------------------------ module state */
const UI = {cat: 'all', query: '', sort: '', ownedOnly: false, board: 'coins',
  adminItem: '', giftCode: '', giftItems: [], view: 'shop', menu: false,
  statsOpen: '', adminUsers: null, adminUsersLoading: false};
let wheelDeg = 0, wheelSpinning = false, busy = false, gradSeq = 0;
const expiredSeen = new Set();

const NOIRX = {
  state: null,
  load, applyPrefs, t, shopHTML, homeHTML, profileHTML, adminHTML, UI, CATKEYS,
  avatarHTML, profileArt, handle,
};
window.NOIRX = NOIRX;

function lang() {
  const l = NOIRX.state && NOIRX.state.prefs && NOIRX.state.prefs.lang;
  return LANGS.some(x => x[0] === l) ? l : 'fa';
}
function mode() {
  const m = NOIRX.state && NOIRX.state.prefs && NOIRX.state.prefs.mode;
  return m === 'light' ? 'light' : 'dark';
}
function me() {
  return (window.NOIR && window.NOIR.S && window.NOIR.S.me)
    || (NOIRX.state && NOIRX.state.profile) || {};
}
function eqOf(m) { return (m && m.equipped) || {}; }
function ownedSet() { return new Set(me().owned || []); }
function levelIdx() {
  const lv = me().level;
  if (typeof lv === 'number') return lv;
  return (lv && (lv.index ?? lv.level)) || 1;
}
function catalog() { return (NOIRX.state && NOIRX.state.catalog) || []; }
function itemById(id) { return catalog().find(i => i.id === id) || null; }
function role() { return (NOIRX.state && NOIRX.state.role) || (me().is_owner ? 'owner' : 'user'); }

function t(key) {
  const l = lang();
  const d = L2[l] || (RTL.includes(l) ? L2.fa : L2.en);
  if (d && d[key]) return d[key];
  if (L2.en[key]) return L2.en[key];
  const x = XTR[l] || (RTL.includes(l) ? XTR.fa : XTR.en);
  if (x && x[key]) return x[key];
  if (XTR.en[key]) return XTR.en[key];
  const i = KEYS.indexOf(key);
  if (i >= 0) return (TR[l] && TR[l][i]) || TR.fa[i] || key;
  return key;
}
function catName(c) {
  const arr = CATS_I18N[lang()] || CATS_I18N.fa;
  return arr[CATKEYS.indexOf(c)] || c;
}
function rarName(r) {
  const arr = RAR_I18N[lang()] || RAR_I18N.fa;
  return arr[['common', 'rare', 'epic', 'legendary'].indexOf(r)] || r || '';
}
function num(n) {
  const loc = (LANGS.find(x => x[0] === lang()) || [])[3] || 'en-US';
  try { return Number(n || 0).toLocaleString(loc); } catch { return String(n || 0); }
}
function itemName(it) {
  if (!it) return '';
  if (RTL.includes(lang()) || String(it.id).startsWith('custom-')) return it.name || it.id;
  return String(it.id).replace(/^(pf|av|bg|badge|pet|fx|bundle|box|boost|theme|custom)-/, '')
    .split('-').map(w => (w ? w[0].toUpperCase() + w.slice(1) : '')).join(' ');
}
function toast(msg) { if (window.NOIR && window.NOIR.toast) window.NOIR.toast(msg); }
function render() { if (window.NOIR && window.NOIR.render) window.NOIR.render(); }
function dd(o) { return window.NOIR_UI.dropdownHTML(o); }
function themeAccent(id) { const p = THEMES[id]; return p ? p[0] : ''; }
function allItemOptions(withNone) {
  const opts = withNone ? [{value: '', label: '— بدون آیتم'}] : [];
  CATKEYS.forEach(c => catalog().filter(it => it.cat === c).forEach(it =>
    opts.push({value: it.id, label: `${catName(c)} — ${itemName(it)}`})));
  return opts;
}

/* Multi-select item picker for gift codes: searchable checkable list +
   selected chips. Selection lives in UI.giftItems; toggling updates the
   DOM in place so the rest of the form (code/coins/xp/uses) is kept. */
function giftItemChipsHTML() {
  if (!UI.giftItems.length)
    return '<span class="small muted">آیتمی انتخاب نشده — می‌تونی چندتا انتخاب کنی</span>';
  return UI.giftItems.map(id => {
    const it = itemById(id);
    return `<button type="button" class="chip x-giftchip" data-act="x-giftitem-remove" data-id="${esc(id)}" title="حذف">${esc(it ? itemName(it) : id)} ✕</button>`;
  }).join('');
}
function giftItemPickerHTML() {
  const rows = [];
  CATKEYS.forEach(c => catalog().filter(it => it.cat === c).forEach(it => {
    const on = UI.giftItems.includes(it.id);
    rows.push(`<button type="button" class="x-giftrow${on ? ' on' : ''}" data-act="x-giftitem-toggle" data-id="${esc(it.id)}" data-name="${esc((catName(c) + ' ' + itemName(it)).toLowerCase())}" aria-pressed="${on}"><span class="x-giftcheck">${on ? '✓' : ''}</span><span class="grow">${esc(catName(c))} — ${esc(itemName(it))}</span></button>`);
  }));
  return `<label class="x-label">🎁 آیتم‌های کد — <span id="x-giftitem-count">${num(UI.giftItems.length)} آیتم انتخاب شده</span></label>
    <div id="x-giftitem-chips" class="x-row" style="margin-bottom:8px">${giftItemChipsHTML()}</div>
    <input id="x-adm-giftitem-search" class="input" data-xinput="x-giftitem-search"
      placeholder="🔍 جست‌وجوی آیتم کد…" autocomplete="off">
    <div id="x-giftitem-list" class="x-giftlist">${rows.join('')}</div>`;
}
function refreshGiftItemPicker() {
  const chips = $('#x-giftitem-chips'), count = $('#x-giftitem-count');
  if (chips) chips.innerHTML = giftItemChipsHTML();
  if (count) count.textContent = num(UI.giftItems.length) + ' آیتم انتخاب شده';
  document.querySelectorAll('#x-giftitem-list .x-giftrow').forEach(r => {
    const on = UI.giftItems.includes(r.dataset.id);
    r.classList.toggle('on', on);
    r.setAttribute('aria-pressed', on);
    const chk = r.querySelector('.x-giftcheck');
    if (chk) chk.textContent = on ? '✓' : '';
  });
}

/* ------------------------------------------------ prefs / load */
function applyPrefs() {
  const l = lang(), L = LANGS.find(x => x[0] === l) || LANGS[0];
  const root = document.documentElement;
  root.lang = l;
  root.dir = L[2];
  root.dataset.mode = mode();
  if (window.NOIR_UI) window.NOIR_UI.applyTheme(eqOf(me()).theme, mode());
}

function setState(s) {
  if (!s || typeof s !== 'object') return;
  NOIRX.state = s;
  if (s.profile && s.profile.coins !== undefined && Array.isArray(s.profile.owned)
      && window.NOIR && window.NOIR.setMe) {
    window.NOIR.setMe(s.profile);
  }
  applyPrefs();
}

/* Merge a mutation response of any documented shape into local state. */
function absorb(r) {
  if (!r || typeof r !== 'object') return;
  if (r.state) setState(r.state);
  else if (r.catalog || r.prefs) setState(r);
  if (r.profile && window.NOIR && window.NOIR.setMe) window.NOIR.setMe(r.profile);
  else if (r.coins !== undefined && Array.isArray(r.owned) && window.NOIR && window.NOIR.setMe) {
    window.NOIR.setMe(r);
  }
  if (NOIRX.state && !r.state && !r.catalog) {
    let touched = false;
    for (const k of ['favorites', 'cart', 'history', 'achievements', 'wheel', 'auction',
                     'referral', 'leaderboard', 'announcement', 'deal', 'admins', 'stats', 'role']) {
      if (r[k] !== undefined) { NOIRX.state[k] = r[k]; touched = true; }
    }
    if (touched) applyPrefs();
  }
  applyPrefs();
}

async function load(fresh) {
  if (window.NOIR && window.NOIR.demo && window.NOIR.demo()) return null;
  const s = await window.NOIR.api('/api/x/state' + (fresh ? '?fresh=1' : ''));
  setState(s);
  return NOIRX.state;
}

/* ------------------------------------------------ copy-block + countdowns */
document.addEventListener('contextmenu', e => {
  if (!e.target.closest('input,textarea,select,[contenteditable]')) e.preventDefault();
});
document.addEventListener('selectstart', e => {
  if (!e.target.closest('input,textarea,select,[contenteditable]')) e.preventDefault();
});

function endsMs(v) {
  if (v === null || v === undefined || v === '') return null;
  if (typeof v === 'number') return v < 1e12 ? v * 1000 : v;
  const p = Date.parse(v);
  return Number.isNaN(p) ? null : p;
}
function fmtMs(ms) {
  const s = Math.max(0, Math.floor(ms / 1000));
  const p = n => String(n).padStart(2, '0');
  return p(Math.floor(s / 3600)) + ':' + p(Math.floor(s % 3600 / 60)) + ':' + p(s % 60);
}
function cdHTML(v) {
  const ms = endsMs(v);
  if (!ms) return '';
  return `<span class="x-countdown num" data-xcd="${ms}">${fmtMs(ms - Date.now())}</span>`;
}
setInterval(() => {
  document.querySelectorAll('[data-xcd]').forEach(el => {
    const end = +el.dataset.xcd, left = end - Date.now();
    el.textContent = fmtMs(left);
    if (left <= 0 && !expiredSeen.has(end)) {
      expiredSeen.add(end);
      setTimeout(() => { load().then(render).catch(() => {}); }, 2500);
    }
  });
}, 1000);

/* ------------------------------------------------ avatar / profile art */
function profileArt(item, size) {
  const it = typeof item === 'string' ? (itemById(item) || {id: item}) : (item || {});
  const c = (typeof it.extra === 'string' && it.extra.startsWith('#')) ? it.extra : '#8b5cf6';
  const gid = 'pfg-' + String(it.id || 'x').replace(/[^a-z0-9-]/gi, '') + '-' + (++gradSeq);
  const body = PF_ART[it.id] || '';
  return `<svg viewBox="0 0 100 100" ${size ? `width="${size}" height="${size}"` : ''} aria-hidden="true">`
    + `<defs><radialGradient id="${gid}" cx=".3" cy=".15" r="1.1">`
    + `<stop offset="0" stop-color="${esc(c)}"/><stop offset="1" stop-color="#120e1e"/></radialGradient></defs>`
    + `<rect width="100" height="100" fill="url(#${gid})"/>${body}</svg>`;
}

function extraOf(id) {
  const it = id && itemById(id);
  return it ? it.extra : null;
}

function avatarHTML(eq, size, avatarId, cls) {
  eq = eq || {};
  size = size || 56;
  let inner;
  if (eq.profile) {
    inner = profileArt(itemById(eq.profile) || {id: eq.profile}, size);
  } else if (eq.avatar && extraOf(eq.avatar)) {
    inner = `<div class="x-av-emoji" style="font-size:${Math.round(size * .55)}px">${esc(extraOf(eq.avatar))}</div>`;
  } else if (window.NOIR && window.NOIR.avatarSVG) {
    inner = window.NOIR.avatarSVG(avatarId || 0, size);
  } else {
    inner = '';
  }
  const pet = eq.pet ? extraOf(eq.pet) : null;
  const fx = eq.effect ? ' ' + esc(eq.effect) : '';
  return `<span class="x-avwrap"><div class="av ${esc(cls || '')} ${eq.frame ? 'frame-' + esc(eq.frame) : ''}${fx}"`
    + ` style="width:${size}px;height:${size}px">${inner}</div>`
    + (pet ? `<span class="x-petbadge" aria-hidden="true">${esc(pet)}</span>` : '')
    + '</span>';
}

function itemPrev(it) {
  const eq = eqOf(me()), x = it.extra;
  switch (it.cat) {
    case 'frame':
      return avatarHTML({profile: eq.profile, avatar: eq.avatar, frame: it.id}, 58, me().avatar_id);
    case 'glow':
      return `<div class="glow-${esc(it.id)} x-prevbox"></div>`;
    case 'name':
      return `<b class="name-${esc(it.id)}" style="font-size:20px">${esc(me().display_name || 'NOIR')}</b>`;
    case 'theme':
      return `<span class="swatch" style="background:${esc(x || '#8b5cf6')}"></span>`;
    case 'bg':
      return `<div class="bg-${esc(it.id)} x-prevbg"></div>`;
    case 'badge':
      return `<span class="x-badge x-badge-lg">${esc(x || itemName(it))}</span>`;
    case 'profile':
      return `<div class="av" style="width:72px;height:72px">${profileArt(it, 72)}</div>`;
    case 'avatar': case 'pet': case 'effect':
      return `<div class="x-prevemoji">${esc(x || '⭐')}</div>`;
    case 'bundle': {
      const parts = Array.isArray(x) ? x.map(id => itemById(id)).filter(Boolean) : [];
      return `<div class="x-prevemoji">📦</div>`
        + (parts.length ? `<span class="small muted x-bundleparts">${parts.map(p => esc(itemName(p))).join(' + ')}</span>` : '');
    }
    default:
      if (typeof x === 'string' && x.startsWith('#')) return `<span class="swatch" style="background:${esc(x)}"></span>`;
      return `<div class="x-prevemoji">${esc(x || '⭐')}</div>`;
  }
}

function isOwned(it, owned) {
  if (owned.has(it.id)) return true;
  if (it.cat === 'bundle' && Array.isArray(it.extra) && it.extra.length) {
    return it.extra.every(id => owned.has(id));
  }
  return false;
}

/* ------------------------------------------------ shop page */
function previewHTML() {
  const m = me(), eq = eqOf(m);
  const badge = eq.badge ? extraOf(eq.badge) : null;
  const lvl = m.level && typeof m.level === 'object' ? m.level : null;
  return `<div class="card x-preview ${eq.glow ? 'glow-' + esc(eq.glow) : ''} ${eq.bg ? 'bg-' + esc(eq.bg) : ''}" id="x-preview"${themeAccent(eq.theme) ? ` style="border-color:color-mix(in srgb,${themeAccent(eq.theme)} 45%,var(--line));background:linear-gradient(155deg,color-mix(in srgb,${themeAccent(eq.theme)} 20%,var(--night)),var(--night) 65%)"` : ''}>
    <div class="row">${avatarHTML(eq, 72, m.avatar_id)}
      <div class="grow">
        <b class="${eq.name ? 'name-' + esc(eq.name) : ''}" style="font-size:20px">${esc(m.display_name || 'NOIR')}</b>
        ${badge ? `<div style="margin-top:3px"><span class="x-badge">${esc(badge)}</span></div>` : ''}
        <div class="muted small" style="margin-top:3px">${esc(t('previewSub'))}</div>
        <div class="small" style="margin-top:4px;color:var(--accent)">👁️ ${esc(t('othersSee'))}</div>
      </div>
      <div class="x-preview-side">
        <span class="pill num" id="x-coins"><span class="coin-ico"></span>${num(m.coins)}</span>
        <span class="x-lvl">${esc(lvl ? lvl.title : '')} ${num(levelIdx())}</span>
      </div>
    </div></div>`;
}

function itemCard(it) {
  const m = me(), eq = eqOf(m), owned = ownedSet();
  const st = NOIRX.state || {};
  const own = isOwned(it, owned), on = eq[it.cat] === it.id;
  const locked = it.level && it.level > levelIdx();
  const deal = st.deal && st.deal.item_id === it.id ? st.deal : null;
  const lim = it.limited || null;
  const bought = !!(lim && (lim.bought || own));
  const soldOut = !!(lim && !bought && (lim.stock ?? 0) <= 0);
  const fav = (st.favorites || []).includes(it.id);
  const inCart = (st.cart || []).includes(it.id);
  const priceBtn = `<button class="btn sm coin block" data-act="x-buy" data-id="${esc(it.id)}" ${(m.coins || 0) < it.price ? 'disabled' : ''}>`
    + (it.base_price && it.price < it.base_price ? `<s class="muted">${num(it.base_price)}</s> ` : '')
    + `${num(it.price)} <span class="coin-ico"></span></button>`;
  const equipBtn = `<button class="btn sm ${on ? '' : 'primary'} block" data-act="x-equip" data-id="${esc(it.id)}" data-on="${on ? 0 : 1}">${esc(on ? t('unequip') : t('equip'))}</button>`;
  let btn;
  if (locked) {
    btn = `<button class="btn sm block" disabled>🔒 ${esc(t('needLevel'))} ${num(it.level)}</button>`;
  } else if (bought) {
    btn = `<button class="btn sm block" disabled>${esc(t('boughtOne'))}</button>`
      + (it.cat !== 'boost' && it.cat !== 'bundle' ? equipBtn : '');
  } else if (soldOut) {
    btn = `<button class="btn sm block" disabled>${esc(t('soldOut'))}</button>`;
  } else if (it.cat === 'boost') {
    btn = priceBtn;
  } else if (own && it.cat === 'bundle') {
    btn = `<button class="btn sm block" disabled>✅ ${esc(t('ownAll'))}</button>`;
  } else if (own) {
    btn = equipBtn;
  } else {
    btn = priceBtn;
  }
  return `<div class="item x-item ${on ? 'on' : ''}">
    <span class="x-rar x-r-${esc(it.rarity || 'common')}">${esc(rarName(it.rarity))}</span>
    ${deal ? `<span class="x-off">${esc(t('deal'))} −${num(deal.pct)}${RTL.includes(lang()) ? '٪' : '%'}</span>` : ''}
    <div class="prev">${itemPrev(it)}</div>
    <b>${esc(itemName(it))}</b>
    <span class="small muted x-desc">${esc(it.desc || '')}</span>
    ${lim ? `<span class="small x-liminfo">⏳ ${esc(t('stock'))}: ${num(lim.stock ?? 0)}`
      + (lim.ends_at ? ` • ${esc(t('endsIn'))} ${cdHTML(lim.ends_at)}` : '')
      + `<br>👤 ${esc(t('onePer'))}</span>` : ''}
    ${btn}
    <div class="x-favcart">
      <button class="btn sm" data-act="x-fav" data-id="${esc(it.id)}" data-on="${fav ? 0 : 1}" aria-pressed="${fav}" aria-label="❤️">${fav ? '❤️' : '🤍'}</button>
      <button class="btn sm" data-act="x-cart" data-id="${esc(it.id)}" data-on="${inCart ? 0 : 1}" aria-pressed="${inCart}" aria-label="🛒">${inCart ? '🛒✅' : '🛒'}</button>
    </div></div>`;
}

function gridHTML() {
  const owned = ownedSet();
  const q = UI.query.trim().toLowerCase();
  let list = catalog().filter(it => !it.hidden
    && (UI.cat === 'all' || it.cat === UI.cat)
    && (!UI.ownedOnly || isOwned(it, owned))
    && (!q || (it.name || '').toLowerCase().includes(q)
      || (it.desc || '').toLowerCase().includes(q)
      || itemName(it).toLowerCase().includes(q)
      || String(it.id).toLowerCase().includes(q)));
  if (UI.sort === 'lo') list = [...list].sort((a, b) => a.price - b.price);
  if (UI.sort === 'hi') list = [...list].sort((a, b) => b.price - a.price);
  if (!list.length) return `<p class="muted" style="text-align:center;padding:30px">${esc(t('notFound'))}</p>`;
  const cats = UI.cat === 'all' ? CATKEYS : [UI.cat];
  return cats.map(c => {
    const items = list.filter(i => i.cat === c);
    if (!items.length) return '';
    return `<div class="head" id="x-catsec-${c}"><h2>${esc(catName(c))}</h2></div>`
      + `<div class="items">${items.map(itemCard).join('')}</div>`;
  }).join('');
}

function renderGrid() {
  const g = $('#x-grid');
  if (g) g.innerHTML = gridHTML();
  document.querySelectorAll('[data-act="x-cat"]').forEach(b =>
    b.setAttribute('aria-pressed', String(b.dataset.id === UI.cat)));
  const ob = $('[data-act="x-owned"]');
  if (ob) ob.setAttribute('aria-pressed', String(UI.ownedOnly));
}

function announcementHTML() {
  const a = NOIRX.state && NOIRX.state.announcement;
  const text = typeof a === 'string' ? a : (a && (a.text || a.message)) || '';
  return text ? `<div class="x-banner">📣 ${esc(text)}</div>` : '';
}

function wheelHTML() {
  const w = (NOIRX.state && NOIRX.state.wheel) || {};
  const prizes = (w.prizes && w.prizes.length ? w.prizes : [50, 100, 20, 200, 0, 150, 75, 300])
    .map(p => (typeof p === 'object' && p !== null ? (p.coins ?? p.amount ?? p.label ?? 0) : p));
  const colors = ['#7c3aed', '#db2777', '#2563eb', '#d97706', '#3f3f46', '#059669', '#9333ea', '#b45309'];
  const seg = 360 / prizes.length;
  const grad = prizes.map((_, i) =>
    `${colors[i % colors.length]} ${i * seg}deg ${(i + 1) * seg}deg`).join(',');
  const labels = prizes.map((p, i) =>
    `<span class="x-wheel-label" style="transform:rotate(${i * seg + seg / 2}deg) translateY(-86px) translateX(-50%)">${num(p)}</span>`).join('');
  const can = !!w.can_spin && !wheelSpinning;
  return `<div class="x-wheelwrap"><div class="x-wptr">▼</div>
    <div class="x-wheel" id="x-wheel" style="transform:rotate(${wheelDeg}deg);background:conic-gradient(${grad})">${labels}</div></div>
    <button class="btn primary block" data-act="x-wheel" ${can ? '' : 'disabled'}>${esc(can || wheelSpinning ? t('spin') : t('spun'))}</button>`;
}

function extrasHTML() {
  const st = NOIRX.state || {}, m = me(), owned = ownedSet(), eq = eqOf(m);
  const daily = m.daily || {};
  const board = (st.leaderboard && st.leaderboard[UI.board]) || [];
  const medal = ['🥇', '🥈', '🥉'];
  const favItems = (st.favorites || []).map(itemById).filter(Boolean);
  const cartItems = (st.cart || []).map(itemById).filter(Boolean);
  const cartTotal = cartItems.reduce((s, it) => s + (it.price || 0), 0);
  const limitedItems = catalog().filter(it => it.limited && !it.hidden);
  const auc = st.auction || null;
  const aucItem = auc ? itemById(auc.item_id) : null;
  const achs = st.achievements || [];
  const hist = st.history || [];
  const ref = st.referral || {};
  const ownedItems = catalog().filter(it => owned.has(it.id) && it.cat !== 'boost');

  const dailyWheel = `<div class="head"><h2>${esc(t('daily'))}</h2></div>
    <div class="card x-card">
      <div class="x-row">
        <div><b>🔥 ${num(daily.streak || 0)}</b> <span class="small muted">${esc(t('streak'))}</span></div>
        <button class="btn primary ${daily.claimed_today ? '' : 'x-claimable'}" data-act="x-daily" ${daily.claimed_today ? 'disabled' : ''}>
          ${esc(daily.claimed_today ? t('claimed') : t('claim') + (daily.next_coins ? ' +' + num(daily.next_coins) : ''))}</button>
      </div>
      <div class="head" style="margin-top:14px"><h2 style="font-size:15px">${esc(t('wheel'))}</h2></div>
      ${wheelHTML()}
    </div>`;

  const leaderboard = `<div class="head"><h2>${esc(t('lb'))}</h2></div>
    <div class="card x-card">
      <div class="x-row" style="margin-bottom:6px">
        ${[['coins', t('byCoins')], ['xp', t('byXP')], ['wins', t('byWins')]].map(([k, label]) =>
          `<button class="chip" data-act="x-board" data-id="${k}" aria-pressed="${UI.board === k}">${esc(label)}</button>`).join('')}
      </div>
      ${board.length ? board.map((e, i) => `<div class="x-lbrow ${e.me ? 'me' : ''}"${e.equipped && themeAccent(e.equipped.theme) ? ` style="border-inline-start:3px solid ${themeAccent(e.equipped.theme)};padding-inline-start:8px;border-radius:10px;background:color-mix(in srgb,${themeAccent(e.equipped.theme)} 8%,transparent)"` : ''}>
          <span class="x-rk">${medal[i] || num(i + 1)}</span>
          ${avatarHTML(e.equipped || {}, 36, e.avatar_id, 'sm')}
          <b class="grow ${e.equipped && e.equipped.name ? 'name-' + esc(e.equipped.name) : ''}">${e.equipped && e.equipped.crown ? '👑 ' : ''}${esc(e.name || '')}${e.me ? ` <span class="small muted">(${esc(t('you'))})</span>` : ''}</b>
          <span class="small muted num">${num(e.value)}</span></div>`).join('')
        : `<p class="small muted">${esc(t('empty'))}</p>`}
    </div>`;

  const limited = limitedItems.length ? `<div class="head"><h2>${esc(t('limited'))}</h2></div>
    <div class="items">${limitedItems.map(itemCard).join('')}</div>` : '';

  const auction = `<div class="head"><h2>${esc(t('auction'))}</h2></div>
    <div class="card x-card">${auc ? `
      <div class="row">${aucItem ? `<div class="prev x-aucprev">${itemPrev(aucItem)}</div>` : ''}
        <div class="grow"><b>${esc(aucItem ? itemName(aucItem) : auc.item_id)}</b>
          <div class="small muted">${esc(t('endsIn'))} ${cdHTML(auc.ends_at)}</div></div></div>
      <p class="small" style="margin:10px 0">${esc(t('curBid'))}: <b class="num">${num(auc.high_bid)} 🪙</b>
        ${auc.high_name ? `• ${esc(auc.high_name)}` : ''}
        ${auc.mine ? `<br>✅ ${esc(t('highest'))}` : ''}</p>
      <div class="x-row">
        <input id="x-bid-amt" class="input num" type="number" inputmode="numeric" min="0"
          value="${(auc.high_bid || 0) + 10}" placeholder="${esc(t('bidAmt'))}" aria-label="${esc(t('bidAmt'))}">
        <button class="btn primary" data-act="x-bid">🔨 ${esc(t('bid'))}</button>
      </div>` : `<p class="small muted">${esc(t('noAuction'))}</p>`}
    </div>`;

  const gift = `<div class="head"><h2>${esc(t('gift'))}</h2></div>
    <div class="card x-card">
      ${st.is_parham ? `
      <p class="small" style="color:var(--accent);font-weight:700">👑 هدیه‌ی آزاد پرهام — از موجودی و آیتم‌های خودت کم نمی‌شه، هرچیزی به هرکسی</p>
      <input id="x-gift-target" class="input" style="margin-top:10px" placeholder="گیرنده: @نام‌کاربری یا آیدی عددی" autocomplete="off">
      <div class="x-row" style="margin-top:8px">
        ${dd({id: 'x-gift-kind', ariaLabel: 'نوع هدیه', value: 'coins',
          options: [{value: 'coins', label: '🪙 سکه'}, {value: 'xp', label: '⭐ امتیاز'}, {value: 'item', label: '🎁 آیتم'}]})}
        <input id="x-gift-amt" class="input num grow" type="number" inputmode="numeric" min="0" value="1000"
          placeholder="مقدار سکه/امتیاز" aria-label="مقدار">
      </div>
      <input id="x-gift-item-search" class="input" style="margin-top:8px" data-xinput="x-dd-search"
        data-menu="x-gift-item-menu" placeholder="🔍 جست‌وجوی آیتم…" autocomplete="off">
      <div style="margin-top:8px">
        ${dd({id: 'x-gift-item', ariaLabel: t('giftItem'), value: catalog().length ? catalog()[0].id : '',
          options: allItemOptions(false)})}
      </div>
      <button class="btn primary block" data-act="x-owner-gift" style="margin-top:10px">🎁 بفرست (رایگان)</button>`
      : `
      <div class="x-row">
        <input id="x-gift-target" class="input" placeholder="${esc(t('giftUser'))}" autocomplete="off">
        <input id="x-gift-amt" class="input num" type="number" inputmode="numeric" min="0" value="100"
          placeholder="${esc(t('giftCoins'))}" aria-label="${esc(t('giftCoins'))}">
      </div>
      <button class="btn primary block" data-act="x-gift" data-kind="coins" style="margin-top:8px">${esc(t('sendGift'))} 🪙</button>
      <div class="x-row" style="margin-top:10px">
        ${dd({id: 'x-gift-item', className: 'grow', ariaLabel: t('giftItem'), value: ownedItems.length ? ownedItems[0].id : '', options: ownedItems.length ? ownedItems.map(it => ({value: it.id, label: itemName(it)})) : [{value: '', label: '—'}]})}
        <button class="btn" data-act="x-gift" data-kind="item">${esc(t('giftItem'))}</button>
      </div>`}
      <div class="head" style="margin-top:14px"><h2 style="font-size:15px">${esc(t('code'))}</h2></div>
      <div class="x-row">
        <input id="x-redeem-code" class="input" placeholder="${esc(t('codePh'))}" autocomplete="off">
        <button class="btn primary" data-act="x-redeem">${esc(t('redeem'))}</button>
      </div>
    </div>`;

  const achievements = `<div class="head"><h2>${esc(t('ach'))}</h2></div>
    <div class="card x-card">${achs.length ? achs.map(a => {
      const goal = a.goal || 1, v = Math.min(a.progress || 0, goal);
      return `<div class="x-ach ${a.unlocked ? 'un' : ''}">
        <span style="font-size:22px">${a.unlocked ? '🏅' : '🔒'}</span>
        <span class="grow"><b class="small">${esc(a.name || a.id)}</b>
          ${a.desc ? `<span class="small muted" style="display:block">${esc(a.desc)}</span>` : ''}
          <span class="x-bar"><i style="width:${Math.round(v / goal * 100)}%"></i></span></span>
        <span class="small muted num">${num(v)}/${num(goal)}${a.reward ? `<br>+${num(a.reward)} 🪙` : ''} ${a.unlocked ? '✅' : ''}</span>
      </div>`;
    }).join('') : `<p class="small muted">${esc(t('empty'))}</p>`}</div>`;

  const favCart = `<div class="head"><h2>${esc(t('fav'))}</h2></div>
    <div class="card x-card">${favItems.length ? favItems.map(it => `<div class="x-lbrow">
        <span class="grow"><b>${esc(itemName(it))}</b></span>
        ${isOwned(it, owned)
          ? `<button class="chip" data-act="x-equip" data-id="${esc(it.id)}" data-on="${eq[it.cat] === it.id ? 0 : 1}">${esc(eq[it.cat] === it.id ? t('unequip') : t('equip'))}</button>`
          : `<button class="chip" data-act="x-buy" data-id="${esc(it.id)}">${num(it.price)} 🪙</button>`}
        <button class="chip" data-act="x-fav" data-id="${esc(it.id)}" data-on="0" aria-label="💔">💔</button>
      </div>`).join('') : `<p class="small muted">${esc(t('empty'))}</p>`}</div>
`;

  const referral = `<div class="head"><h2>${esc(t('ref'))}</h2></div>
    <div class="card x-card">
      <p class="small muted">${esc(t('refDesc'))}</p>
      <div class="x-row">
        <input id="x-ref-own" class="input ltr" readonly value="${esc(ref.code || '')}" aria-label="${esc(t('yourCode'))}">
        <button class="btn primary" data-act="x-copy" data-copy="${esc(ref.code || '')}">${esc(t('copy'))}</button>
      </div>
      <p class="small" style="margin:8px 0">👥 ${num(ref.count || 0)} ${esc(t('invited'))}</p>
      <div class="x-row">
        <input id="x-ref-code" class="input ltr" placeholder="${esc(t('enterRef'))}" autocomplete="off">
        <button class="btn" data-act="x-referral">${esc(t('redeem'))}</button>
      </div>
    </div>`;

  const history = `<div class="head"><h2>${esc(t('hist'))}</h2></div>
    <div class="card x-card">${hist.length ? hist.slice(0, 30).map(h => {
      const ms = endsMs(h.ts);
      const date = ms ? new Date(ms).toLocaleDateString((LANGS.find(x => x[0] === lang()) || [])[3] || 'en-US') : '';
      const coins = h.coins || 0;
      return `<div class="x-histrow"><span>${esc(h.detail || h.kind || '')}</span>
        <span class="muted num">${esc(date)}${coins ? ` • ${coins > 0 ? '+' : '−'}${num(Math.abs(coins))} 🪙` : ''}</span></div>`;
    }).join('') : `<p class="small muted">${esc(t('noHist'))}</p>`}</div>`;

  return dailyWheel + leaderboard + limited + auction + gift + achievements + favCart + referral + history;
}

function cartCount() { return ((NOIRX.state && NOIRX.state.cart) || []).length; }

function drawerHTML() {
  if (!UI.menu) return '';
  const counts = {};
  catalog().forEach(it => { if (!it.hidden) counts[it.cat] = (counts[it.cat] || 0) + 1; });
  return `<div class="x-drawer-scrim" data-act="x-menu-close"></div>
  <aside class="x-drawer" role="dialog" aria-label="${esc(t('shop'))}">
    <div class="x-drawer-head"><h2>☰ ${esc(t('shop'))}</h2>
      <button class="x-iconbtn" data-act="x-menu-close" aria-label="✖">✖</button></div>
    <button class="x-drawer-link" data-act="x-menu-cart">🛒 <span>${esc(t('cart').replace('🛒 ', ''))}</span>
      <span class="x-dcount num">${num(cartCount())}</span></button>
    <button class="x-drawer-link" data-act="x-menu-cat" data-id="all" aria-current="${UI.cat === 'all'}">✨ <span>${esc(t('all'))}</span></button>
    ${CATKEYS.map(c => `<button class="x-drawer-link" data-act="x-menu-cat" data-id="${c}" aria-current="${UI.cat === c}">
      <span>${esc(catName(c))}</span><span class="x-dcount num">${num(counts[c] || 0)}</span></button>`).join('')}
  </aside>`;
}

function cartHTML() {
  const st = NOIRX.state || {}, m = me();
  const items = (st.cart || []).map(itemById).filter(Boolean);
  const total = items.reduce((sum, it) => sum + (it.price || 0), 0);
  return `<section class="x-shop x-cartpage">
    <div class="x-shophead">
      <button class="x-iconbtn" data-act="x-cart-back" aria-label="${esc(t('back'))}">➜</button>
      <h2>${esc(t('cart'))}</h2>
      <span class="pill num"><span class="coin-ico"></span>${num(m.coins)}</span>
    </div>
    <div class="card x-card" style="margin-top:14px">
      ${items.length ? items.map(it => `<div class="x-cartrow">
          <div class="x-cartprev">${itemPrev(it)}</div>
          <div class="grow"><b>${esc(itemName(it))}</b>
            <div class="small muted">${esc(catName(it.cat))}</div></div>
          <span class="small muted num">${num(it.price)} 🪙</span>
          <button class="chip" data-act="x-cart" data-id="${esc(it.id)}" data-on="0" aria-label="✖">✖</button>
        </div>`).join('')
        + `<div class="x-carttotal"><b>${esc(t('total'))}: ${num(total)} 🪙</b>
            <button class="btn primary" data-act="x-checkout" ${(m.coins || 0) < total ? 'disabled' : ''}>${esc(t('checkout'))}</button></div>
           ${(m.coins || 0) < total ? `<p class="small" style="color:var(--lose);margin-top:8px">${esc(t('insufficient'))}</p>` : ''}`
        : `<p class="small muted" style="text-align:center;padding:18px 0">${esc(t('empty'))} 🛒</p>
           <button class="btn primary block" data-act="x-cart-back">${esc(t('openShop'))}</button>`}
    </div>
  </section>`;
}

function shopHTML() {
  if (!NOIRX.state) return '<section><div class="empty">…</div></section>';
  if (UI.view === 'cart') return cartHTML();
  const m = me();
  return `<section class="x-shop">
    ${announcementHTML()}
    ${previewHTML()}
    <div class="x-shophead">
      <button class="x-iconbtn" data-act="x-menu" aria-label="☰">☰</button>
      <h2>${esc(t('shop'))}</h2>
      <button class="x-iconbtn" data-act="x-cart-open" aria-label="${esc(t('cart'))}">🛒${cartCount() ? `<span class="x-cartbadge num">${num(cartCount())}</span>` : ''}</button>
      <span class="pill num"><span class="coin-ico"></span>${num(m.coins)}</span>
    </div>
    <p class="small muted" style="margin:6px 2px 10px">${esc(t('desc'))}</p>
    <div class="x-row x-toolbar">
      <input id="x-search" class="input grow" data-xinput="x-search" value="${esc(UI.query)}"
        placeholder="${esc(t('search'))}" autocomplete="off" aria-label="${esc(t('search'))}">
      ${dd({id: 'x-sort', xchange: 'x-sort', ariaLabel: t('sortDef'), value: UI.sort,
        options: [{value: '', label: t('sortDef')}, {value: 'lo', label: t('sortLo')}, {value: 'hi', label: t('sortHi')}]})}
      <button class="chip" data-act="x-owned" aria-pressed="${UI.ownedOnly}">${esc(t('ownedOnly'))}</button>
    </div>
    <div class="chips x-chips">
      <button class="chip" data-act="x-cat" data-id="all" aria-pressed="${UI.cat === 'all'}">${esc(t('all'))}</button>
      ${CATKEYS.map(c => `<button class="chip" data-act="x-cat" data-id="${c}" aria-pressed="${UI.cat === c}">${esc(catName(c))}</button>`).join('')}
    </div>
    <div id="x-grid">${gridHTML()}</div>
    ${extrasHTML()}
    ${drawerHTML()}
  </section>`;
}

function homeHTML() {
  if (!NOIRX.state) return '';
  const m = me(), daily = m.daily || {};
  const canWheel = !!(NOIRX.state.wheel && NOIRX.state.wheel.can_spin);
  return `${announcementHTML()}
    <div class="head"><h2>${esc(t('wheel'))}</h2></div>
    <div class="card x-card">
      <div class="x-row">
        <div class="small">
          <div>${esc(canWheel ? t('wheelReady') : t('wheelDone'))}</div>
          <div>${esc(daily.claimed_today ? t('dailyDoneToday') : t('dailyReady'))}</div>
        </div>
        <button class="btn primary ${canWheel || !daily.claimed_today ? 'x-claimable' : ''}" data-act="x-goto" data-id="store">${esc(t('openShop'))}</button>
      </div>
    </div>`;
}

function profileHTML() {
  if (!NOIRX.state) return '';
  const st = NOIRX.state, ref = st.referral || {}, achs = st.achievements || [];
  const unlocked = achs.filter(a => a.unlocked).length;
  return `<div class="head"><h2>${esc(t('langLabel'))} / ${esc(t('modeLabel'))}</h2></div>
    <div class="card x-card">
      <div class="x-row">
        ${dd({id: 'x-lang', className: 'grow', xchange: 'x-lang', ariaLabel: t('langLabel'), value: lang(), options: LANGS.map(([code, label]) => ({value: code, label}))})}
        <button class="btn" data-act="x-mode">${mode() === 'dark' ? '☀️ ' + esc(t('light')) : '🌙 ' + esc(t('dark'))}</button>
      </div>
      <div class="kv" style="margin-top:8px"><span>${esc(t('yourCode'))}</span>
        <b class="ltr">${esc(ref.code || '—')}</b></div>
      <div class="kv"><span>👥 ${esc(t('invited'))}</span><b class="num">${num(ref.count || 0)}</b></div>
      <div class="kv"><span>🏅 ${esc(t('achSummary'))}</span>
        <b class="num">${num(unlocked)} / ${num(achs.length)}</b></div>
    </div>`;
}

/* ------------------------------------------------ admin / owner panel */
function fmtTehran(ts) {
  if (!ts) return '—';
  try {
    return new Date(ts * 1000).toLocaleString('fa-IR',
      {timeZone: 'Asia/Tehran', year: 'numeric', month: '2-digit', day: '2-digit',
       hour: '2-digit', minute: '2-digit'});
  } catch { return '—'; }
}
function adminUserRowsHTML(kind) {
  if (UI.adminUsersLoading) return '<p class="small muted">⏳ در حال بارگذاری…</p>';
  const data = UI.adminUsers;
  if (!data) return '<p class="small muted">—</p>';
  const list = kind === 'coins' ? (data.by_coins || []) : (data.users || []);
  if (!list.length) return '<p class="small muted">—</p>';
  return list.map(u => {
    const who = `<b>${esc(u.name || '—')}</b>${u.username ? ' <span class="ltr">@' + esc(u.username) + '</span>' : ''} <span class="muted ltr">${esc(u.user_id)}</span>`;
    if (kind === 'coins')
      return `<div class="x-userrow"><span class="grow small">${who}</span><b class="num">🪙 ${num(u.coins)}</b></div>`;
    return `<div class="x-userrow col"><div class="x-row"><span class="grow small">${who}</span>
      <b class="num small">🪙 ${num(u.coins)} • ⭐ ${num(u.xp)} XP</b></div>
      <div class="small muted">عضویت: ${esc(fmtTehran(u.joined))} • آخرین بازدید: ${esc(fmtTehran(u.last_visit))}</div>
      <div class="small muted">آخرین کار: ${esc(u.last_action || '—')}${u.last_action_ts ? ' (' + esc(fmtTehran(u.last_action_ts)) + ')' : ''}</div></div>`;
  }).join('');
}
function adminHTML() {
  const r = role();
  if (!NOIRX.state || (r !== 'admin' && r !== 'owner')) return '';
  const st = NOIRX.state;
  const items = catalog();
  if (!items.some(i => i.id === UI.adminItem)) UI.adminItem = items.length ? items[0].id : '';
  const sel = itemById(UI.adminItem);
  const stats = st.stats && typeof st.stats === 'object'
    ? Object.entries(st.stats).map(([k, v]) => {
        const open = (k === 'users' && UI.statsOpen === 'users')
          || (k === 'coins_total' && UI.statsOpen === 'coins');
        const row = `<button type="button" class="kv x-statrow" data-act="x-admin-stats" data-id="${esc(k)}" aria-expanded="${open}"><span>${esc(k)} ${open ? '▾' : '▸'}</span><b class="num">${esc(typeof v === 'object' ? JSON.stringify(v) : num(v))}</b></button>`;
        return row + (open ? `<div class="x-userlist">${adminUserRowsHTML(k === 'coins_total' ? 'coins' : 'users')}</div>` : '');
      }).join('')
    : '';
  const admins = st.admins || [];
  return `<div class="head"><h2>${esc(t('owner'))}</h2></div>
  <div class="card x-card x-admin">
    <p class="small muted">${esc(t('adminNote'))}</p>
    ${stats ? `<div class="x-stats">${stats}</div>` : ''}

    <label class="x-label">🚫 ${lang() === 'fa' ? 'مسدودسازی کاربر' : 'Block user'}</label>
    ${(st.blocked || []).length ? (st.blocked || []).map(b => `<div class="x-lbrow">
        <span class="grow small">🚫 ${esc(b.name || '')} ${b.username ? '@' + esc(b.username) : ''} <b class="ltr">${esc(b.user_id)}</b>${b.reason ? ' — ' + esc(b.reason) : ''}</span>
        <button class="chip" data-act="x-admin-unblock" data-id="${esc(b.user_id)}">${lang() === 'fa' ? 'رفع مسدودی' : 'Unblock'}</button></div>`).join('')
      : `<p class="small muted">${lang() === 'fa' ? 'فعلاً کسی مسدود نیست.' : 'Nobody is blocked.'}</p>`}
    <div class="x-row" style="margin-top:8px">
      <input id="x-adm-block" class="input num ltr" placeholder="${lang() === 'fa' ? 'آیدی عددی کاربر' : 'Numeric user ID'}" autocomplete="off">
      <input id="x-adm-block-reason" class="input grow" placeholder="${lang() === 'fa' ? 'دلیل (اختیاری)' : 'Reason (optional)'}" autocomplete="off">
      <button class="btn" data-act="x-admin-block">${lang() === 'fa' ? 'مسدود کن' : 'Block'}</button>
    </div>


    <label class="x-label" for="x-adm-item">${esc(t('pickItem'))}</label>
    ${dd({id: 'x-adm-item', xchange: 'x-admin-item', ariaLabel: t('pickItem'), value: UI.adminItem, options: items.map(it => ({value: it.id, label: `${itemName(it)} (${catName(it.cat)})${it.hidden ? ' 🚫' : ''}${it.limited ? ' ⏳' : ''}`}))})}
    <div class="x-grid2">
      <div><label class="x-label" for="x-adm-price">${esc(t('newPrice'))}</label>
        <input id="x-adm-price" class="input num" type="number" inputmode="numeric" min="0"
          value="${sel ? (sel.base_price ?? sel.price ?? 0) : 0}"></div>
      <div><label class="x-label">&nbsp;</label>
        <button class="btn primary block" data-act="x-admin-price">${esc(t('setPrice'))}</button></div>
    </div>
    <div class="x-row" style="margin-top:8px">
      <button class="btn" data-act="x-admin-hide">${esc(t('showItem'))}: ${esc(sel && sel.hidden ? t('hidden') : t('visible'))}</button>
      <button class="btn" data-act="x-admin-custom-del" style="color:var(--lose)">${esc(t('delItem'))}</button>
    </div>

    <div class="x-grid2">
      <div><label class="x-label" for="x-adm-deal">${esc(t('dealPct'))}</label>
        <input id="x-adm-deal" class="input num" type="number" inputmode="numeric" min="0" max="90"
          value="${st.deal ? (st.deal.pct ?? 30) : 30}"></div>
      <div><label class="x-label">&nbsp;</label>
        <button class="btn block" data-act="x-admin-deal">${esc(t('apply'))}</button></div>
    </div>

    <label class="x-label" for="x-adm-ann">${esc(t('announcement'))}</label>
    <div class="x-row">
      <input id="x-adm-ann" class="input grow" value="${esc(typeof st.announcement === 'string' ? st.announcement : '')}">
      <button class="btn" data-act="x-admin-ann">${esc(t('apply'))}</button>
    </div>

    <label class="x-label">🎟️ ساخت کد هدیه — سکه و/یا امتیاز و/یا چند آیتم</label>
    <div class="x-grid2">
      <input id="x-adm-giftcode-text" class="input ltr" placeholder="کد دلخواه (خالی = خودکار)" autocomplete="off">
      <input id="x-adm-giftamt" class="input num" type="number" inputmode="numeric" min="0" value="250" placeholder="سکه" aria-label="سکه">
    </div>
    <div class="x-grid2" style="margin-top:8px">
      <input id="x-adm-giftxp" class="input num" type="number" inputmode="numeric" min="0" value="0" placeholder="امتیاز XP" aria-label="امتیاز">
      <input id="x-adm-giftuses" class="input num" type="number" inputmode="numeric" min="1" value="1" placeholder="چند نفر؟" aria-label="تعداد نفر">
    </div>
    ${giftItemPickerHTML()}
    <div class="x-row" style="margin-top:8px">
      ${dd({id: 'x-adm-giftexp', className: 'grow', ariaLabel: 'انقضا', value: '0',
        options: [{value: '0', label: '♾️ بدون انقضا'}, {value: '1', label: '⏳ ۱ ساعت'},
          {value: '24', label: '⏳ ۲۴ ساعت'}, {value: '168', label: '⏳ ۷ روز'},
          {value: '720', label: '⏳ ۳۰ روز'}]})}
      <button class="btn primary" data-act="x-admin-giftcode">${esc(t('genCode'))}</button>
    </div>
    ${UI.giftCode ? `<p class="small" style="margin:8px 0">🎟️ <b class="ltr">${esc(UI.giftCode)}</b>
      <button class="chip" data-act="x-copy" data-copy="${esc(UI.giftCode)}">${esc(t('copy'))}</button></p>` : ''}
    ${(st.gift_codes || []).length ? `<label class="x-label">کدهای موجود</label>` + st.gift_codes.map(gc => {
        const gcItems = (gc.item_ids && gc.item_ids.length ? gc.item_ids
          : (gc.item_id ? [gc.item_id] : []))
          .map(id => { const it = itemById(id); return it ? itemName(it) : id; });
        const exp = gc.expires_at ? new Date(gc.expires_at * 1000).toLocaleString('fa-IR') : 'بدون انقضا';
        const parts = [gc.coins ? num(gc.coins) + ' 🪙' : '', gc.xp ? num(gc.xp) + ' ⭐' : '',
          gcItems.length ? '🎁 ' + gcItems.join('، ') : ''].filter(Boolean).join(' + ');
        return `<div class="x-lbrow"><span class="grow small"><b class="ltr">${esc(gc.code)}</b> — ${esc(parts)}
          <span class="muted">• ${num(gc.used)}/${num(gc.max_uses)} نفر • تا ${esc(exp)}${gc.active ? '' : ' • 🚫 غیرفعال'}</span></span>
          <button class="chip" data-act="x-code-toggle" data-id="${esc(gc.code)}" data-on="${gc.active ? 0 : 1}">${gc.active ? 'غیرفعال' : 'فعال'}</button>
          <button class="chip" data-act="x-code-delete" data-id="${esc(gc.code)}">🗑️</button></div>`;
      }).join('') : ''}

    <div class="x-grid2">
      <div><label class="x-label" for="x-adm-stock">${esc(t('limitedStock'))}</label>
        <input id="x-adm-stock" class="input num" type="number" inputmode="numeric" min="0"
          value="${sel && sel.limited ? (sel.limited.stock ?? 0) : 5}"></div>
      <div><label class="x-label" for="x-adm-days">${esc(t('limitedHours'))}</label>
        <input id="x-adm-days" class="input num" type="number" inputmode="numeric" min="1" max="365" value="2"></div>
    </div>
    <div class="x-row" style="margin-top:8px">
      <button class="btn" data-act="x-admin-limited">⏳ ${esc(t('setLimited'))}</button>
      <button class="btn" data-act="x-admin-limited-reset">${esc(t('resetLimited'))}</button>
    </div>

    <label class="x-label">${esc(t('addItem'))}</label>
    <div class="x-grid2">
      <input id="x-adm-cname" class="input" placeholder="${esc(t('itemNamePh'))}">
      <input id="x-adm-cprice" class="input num" type="number" inputmode="numeric" min="0"
        placeholder="${esc(t('price'))}" value="100" aria-label="${esc(t('price'))}">
    </div>
    <input id="x-adm-cdesc" class="input" style="margin-top:8px" placeholder="${esc(t('customDesc'))}">
    <div class="x-grid2" style="margin-top:8px">
      ${dd({id: 'x-adm-ccat', ariaLabel: t('category'), value: 'profile', options: CATKEYS.filter(c => c !== 'bundle').map(c => ({value: c, label: catName(c)}))})}
      ${dd({id: 'x-adm-crar', ariaLabel: t('rarity'), value: 'common', options: ['common', 'rare', 'epic', 'legendary'].map(x => ({value: x, label: rarName(x)}))})}
    </div>
    <button class="btn primary block" data-act="x-admin-custom-add" style="margin-top:8px">${esc(t('addItem'))}</button>

    ${r === 'owner' ? `<label class="x-label">${esc(t('admins'))}</label>
      ${admins.length ? admins.map(a => {
        const id = typeof a === 'object' && a !== null ? (a.id ?? a.user_id ?? a.target ?? '') : a;
        const label = typeof a === 'object' && a !== null ? (a.name || a.username || id) : a;
        return `<div class="x-lbrow"><span class="grow small">🛡️ ${esc(label)}</span>
          <button class="chip" data-act="x-admin-admin-del" data-id="${esc(id)}">${esc(t('remove'))}</button></div>`;
      }).join('') : '<p class="small muted">—</p>'}
      <div class="x-row" style="margin-top:8px">
        <input id="x-adm-admin" class="input num ltr" placeholder="${esc(t('addAdmin'))}" autocomplete="off">
        <button class="btn" data-act="x-admin-admin-add">${esc(t('addAdmin'))}</button>
      </div>` : ''}
  </div>${window.NOIR_OWNER ? window.NOIR_OWNER.html() : ''}`;
}

/* ------------------------------------------------ fx helpers */
function flyCoins(fromEl) {
  try {
    const target = $('#x-coins') || $('#x-preview');
    const tr = target ? target.getBoundingClientRect() : {left: innerWidth / 2, top: 60, width: 0};
    const fr = fromEl && fromEl.getBoundingClientRect
      ? fromEl.getBoundingClientRect() : {left: innerWidth / 2, top: innerHeight * .62, width: 0};
    for (let i = 0; i < 6; i++) {
      const s = document.createElement('span');
      s.className = 'x-coinfly';
      s.textContent = '🪙';
      const x = fr.left + fr.width / 2 + (Math.random() * 60 - 30);
      const y = fr.top;
      s.style.left = x + 'px';
      s.style.top = y + 'px';
      s.style.setProperty('--fx', (tr.left + tr.width / 2 - x) + 'px');
      s.style.setProperty('--fy', (tr.top - y) + 'px');
      s.style.animationDelay = (i * .07) + 's';
      document.body.appendChild(s);
      setTimeout(() => s.remove(), 1300);
    }
  } catch { /* fx is cosmetic */ }
}

function confetti() {
  try {
    const cols = ['#ffb648', '#9b6cff', '#3fe0b5', '#ff6b9d', '#3fe0ff', '#fff'];
    for (let i = 0; i < 46; i++) {
      const s = document.createElement('span');
      s.className = 'x-confetti';
      s.style.left = Math.random() * 100 + 'vw';
      s.style.background = cols[i % cols.length];
      s.style.animationDuration = (1.6 + Math.random() * 1.6) + 's';
      s.style.animationDelay = (Math.random() * .5) + 's';
      document.body.appendChild(s);
      setTimeout(() => s.remove(), 3800);
    }
  } catch { /* fx is cosmetic */ }
}

function playFx(effectId) {
  const p = $('#x-preview');
  if (!p || !effectId) return;
  p.classList.remove('fx-sparkle', 'fx-lightning', 'fx-confetti');
  void p.offsetWidth;
  p.classList.add(effectId);
}

/* ------------------------------------------------ actions */
const val = id => { const e = $(id); return e ? e.value.trim() : ''; };
const intVal = id => Math.trunc(Number(val(id)) || 0);

async function post(path, body, okMsg, opts = {}) {
  if (busy) return null;
  busy = true;
  try {
    const r = await window.NOIR.api(path, 'POST', body);
    absorb(r);
    if (!opts.noRefresh && !(r && (r.state || r.catalog || r.profile))) {
      try { await load(); } catch { /* keep absorbed state */ }
    }
    if (okMsg) toast(typeof okMsg === 'function' ? okMsg(r) : okMsg);
    if (window.NOIR.sfx && opts.sfx) window.NOIR.sfx(opts.sfx);
    if (!opts.noRender) render();
    return r;
  } finally {
    busy = false;
  }
}

async function handle(act, d, el) {
  if (!act || !act.startsWith('x-')) return false;
  d = d || {};
  try {
    switch (act) {
      /* local UI state */
      case 'x-cat': UI.cat = d.id || 'all'; renderGrid(); return true;
      case 'x-menu': UI.menu = true; render(); return true;
      case 'x-menu-close': UI.menu = false; render(); return true;
      case 'x-menu-cart': UI.menu = false; UI.view = 'cart'; render(); window.scrollTo(0, 0); return true;
      case 'x-cart-open': UI.view = 'cart'; render(); window.scrollTo(0, 0); return true;
      case 'x-cart-back': UI.view = 'shop'; render(); return true;
      case 'x-menu-cat': {
        UI.menu = false; UI.view = 'shop'; UI.cat = d.id || 'all';
        UI.query = ''; UI.ownedOnly = false; render();
        requestAnimationFrame(() => {
          const sec = document.getElementById('x-catsec-' + UI.cat) || $('#x-grid');
          if (sec && sec.scrollIntoView) sec.scrollIntoView({behavior: 'smooth', block: 'start'});
        });
        return true;
      }
      case 'x-owned': UI.ownedOnly = !UI.ownedOnly; renderGrid(); return true;
      case 'x-search': UI.query = el ? el.value : ''; renderGrid(); return true;
      case 'x-dd-search': {
        const menu = document.getElementById(d.menu || '');
        const q = (el ? el.value : '').trim().toLowerCase();
        if (menu) menu.querySelectorAll('[data-noir-dd-opt]').forEach(o =>
          o.style.display = !q || o.textContent.toLowerCase().includes(q) ? '' : 'none');
        return true;
      }
      case 'x-giftitem-search': {
        const q = (el ? el.value : '').trim().toLowerCase();
        document.querySelectorAll('#x-giftitem-list .x-giftrow').forEach(r =>
          r.style.display = !q || (r.dataset.name || '').includes(q) ? '' : 'none');
        return true;
      }
      case 'x-giftitem-toggle': {
        const id = d.id || '';
        if (!id) return true;
        UI.giftItems = UI.giftItems.includes(id)
          ? UI.giftItems.filter(x => x !== id) : [...UI.giftItems, id];
        refreshGiftItemPicker();
        return true;
      }
      case 'x-giftitem-remove': {
        UI.giftItems = UI.giftItems.filter(x => x !== (d.id || ''));
        refreshGiftItemPicker();
        return true;
      }
      case 'x-sort': UI.sort = el ? el.value : ''; renderGrid(); return true;
      case 'x-board': UI.board = d.id || 'coins'; render(); return true;
      case 'x-admin-stats': {
        const kind = d.id === 'coins_total' ? 'coins' : 'users';
        if (UI.statsOpen === kind) { UI.statsOpen = ''; render(); return true; }
        UI.statsOpen = kind;
        if (!UI.adminUsers && !UI.adminUsersLoading && window.NOIR && window.NOIR.api) {
          UI.adminUsersLoading = true; render();
          try { UI.adminUsers = await window.NOIR.api('/api/x/admin/users'); }
          catch { toast('لیست کاربرها نیومد 😅'); UI.statsOpen = ''; }
          UI.adminUsersLoading = false;
        }
        render();
        return true;
      }
      case 'x-goto': if (window.NOIR.go) window.NOIR.go(d.id || 'store'); return true;
      case 'x-copy': {
        const text = d.copy || '';
        try { await navigator.clipboard.writeText(text); }
        catch { const i = $('#x-ref-own'); if (i) i.select(); }
        toast(t('copied'));
        return true;
      }
      case 'x-admin-item': {
        UI.adminItem = el ? el.value : '';
        const it = itemById(UI.adminItem);
        const price = $('#x-adm-price'), stock = $('#x-adm-stock');
        if (price && it) price.value = it.base_price ?? it.price ?? 0;
        if (stock && it) stock.value = it.limited ? (it.limited.stock ?? 0) : 5;
        const hideBtn = $('[data-act="x-admin-hide"]');
        if (hideBtn) hideBtn.textContent = t('showItem') + ': ' + (it && it.hidden ? t('hidden') : t('visible'));
        return true;
      }

      /* shop mutations */
      case 'x-buy': {
        const it = itemById(d.id);
        const r = await post('/api/x/buy', {item_id: d.id}, null, {sfx: 'coin'});
        if (r) {
          const reward = typeof r.reward === 'number' ? r.reward
            : (r.reward && (r.reward.coins ?? r.reward.amount)) || 0;
          toast(reward > 0 ? `🪙 +${num(reward)}` : t('bought'));
          flyCoins(el);
          if (reward > 0 || (it && it.cat === 'boost')) confetti();
          if (it && it.cat === 'effect') playFx(it.id);
        }
        return true;
      }
      case 'x-equip': {
        const on = d.on === '1';
        const it = itemById(d.id);
        const r = await post('/api/store/equip', {item_id: d.id, on},
          on ? t('equipped') : t('unequipped'), {noRefresh: true});
        if (r && on && it && it.cat === 'effect') playFx(it.id);
        return true;
      }
      case 'x-fav': case 'x-cart': {
        const it = itemById(d.id), on = d.on === '1';
        if (act === 'x-cart' && on && it && it.limited && isOwned(it, ownedSet())) {
          toast(t('boughtOne'));
          return true;
        }
        const key = act === 'x-fav' ? 'favorites' : 'cart';
        const r = await post('/api/x/' + (act === 'x-fav' ? 'fav' : 'cart'),
          {item_id: d.id, on}, null, {noRefresh: true, noRender: true});
        if (r && NOIRX.state && !(r.state || r[key])) {
          const arr = new Set(NOIRX.state[key] || []);
          if (on) arr.add(d.id); else arr.delete(d.id);
          NOIRX.state[key] = [...arr];
        }
        if (act === 'x-cart') toast(on ? '🛒 +1' : '🛒 −1');
        render();
        return true;
      }
      case 'x-checkout': {
        const r = await post('/api/x/cart/checkout', {}, t('checkoutDone'), {sfx: 'coin'});
        if (r) { flyCoins(el); confetti(); }
        return true;
      }
      case 'x-daily': {
        const r = await post('/api/daily/claim', {}, null, {sfx: 'coin'});
        if (r) {
          const c = r.reward && r.reward.coins;
          toast(c ? `🎁 +${num(c)} 🪙` : t('dailyDone'));
          flyCoins(el);
        }
        return true;
      }
      case 'x-wheel': {
        const w = (NOIRX.state && NOIRX.state.wheel) || {};
        if (wheelSpinning || !w.can_spin || busy) return true;
        wheelSpinning = true; busy = true;
        try {
          const r = await window.NOIR.api('/api/x/wheel', 'POST', {});
          const prizes = (w.prizes && w.prizes.length ? w.prizes : [50, 100, 20, 200, 0, 150, 75, 300]);
          const idx = Number.isInteger(r.index) ? r.index : 0;
          const seg = 360 / prizes.length;
          wheelDeg += 360 * 6 + (360 - (idx * seg + seg / 2)) - (wheelDeg % 360);
          const wheelEl = $('#x-wheel');
          if (wheelEl) wheelEl.style.transform = `rotate(${wheelDeg}deg)`;
          if (el) el.disabled = true;
          await new Promise(res => setTimeout(res, 4350));
          absorb(r);
          const prize = typeof r.prize === 'number' ? r.prize
            : (r.prize && (r.prize.coins ?? r.prize.amount)) || 0;
          render();
          toast(prize > 0 ? `🎡 ${t('wheelWin')}: +${num(prize)} 🪙` : '😅 0');
          if (prize > 0) { confetti(); flyCoins(el); if (window.NOIR.sfx) window.NOIR.sfx('coin'); }
        } finally {
          wheelSpinning = false; busy = false;
        }
        return true;
      }
      case 'x-gift': {
        const target = val('#x-gift-target');
        if (!target) { toast(t('fillFields')); return true; }
        if (d.kind === 'item') {
          const itemId = val('#x-gift-item');
          if (!itemId) { toast(t('fillFields')); return true; }
          await post('/api/x/gift', {target, kind: 'item', item_id: itemId}, t('giftSent'));
        } else {
          const amount = intVal('#x-gift-amt');
          if (!amount || amount < 0) { toast(t('fillFields')); return true; }
          if (amount > (me().coins || 0)) { toast(t('insufficient')); return true; }
          await post('/api/x/gift', {target, kind: 'coins', amount}, t('giftSent'));
        }
        return true;
      }
      case 'x-owner-gift': {
        const target = val('#x-gift-target');
        const kind = val('#x-gift-kind') || 'coins';
        if (!target) { toast(t('fillFields')); return true; }
        const body = {target, kind};
        if (kind === 'item') body.item_id = val('#x-gift-item');
        else body.amount = intVal('#x-gift-amt');
        if (kind !== 'item' && !body.amount) { toast(t('fillFields')); return true; }
        await post('/api/x/gift', body, '🎁 هدیه فرستاده شد (بدون کم شدن از تو)');
        return true;
      }
      case 'x-redeem': {
        const code = val('#x-redeem-code');
        if (!code) { toast(t('fillFields')); return true; }
        const r = await post('/api/x/redeem', {code}, null, {sfx: 'coin'});
        if (r) {
          const c = r.coins ?? r.amount ?? (r.reward && r.reward.coins);
          const xpv = r.reward && r.reward.xp;
          const nItems = (r.reward && r.reward.item_ids && r.reward.item_ids.length) || 0;
          toast(c || xpv || nItems ? `🎟️ ${c ? '+' + num(c) + ' 🪙 ' : ''}${xpv ? '+' + num(xpv) + ' ⭐ ' : ''}${nItems ? '+' + num(nItems) + ' 🎁' : ''}` : t('redeemed'));
          flyCoins(el);
        }
        return true;
      }
      case 'x-bid': {
        const amount = intVal('#x-bid-amt');
        const auc = NOIRX.state && NOIRX.state.auction;
        if (!amount || (auc && amount <= (auc.high_bid || 0))) { toast(t('fillFields')); return true; }
        await post('/api/x/auction/bid', {amount}, t('bidDone'));
        return true;
      }
      case 'x-referral': {
        const code = val('#x-ref-code');
        if (!code) { toast(t('fillFields')); return true; }
        await post('/api/x/referral', {code}, t('refDone'), {sfx: 'coin'});
        return true;
      }
      case 'x-lang': {
        const code = el ? el.value : 'fa';
        if (NOIRX.state) {
          NOIRX.state.prefs = {...(NOIRX.state.prefs || {}), lang: code};
          applyPrefs(); render();
        }
        await post('/api/x/prefs', {lang: code, mode: mode()}, t('saved'));
        return true;
      }
      case 'x-mode': {
        const next = mode() === 'dark' ? 'light' : 'dark';
        if (NOIRX.state) {
          NOIRX.state.prefs = {...(NOIRX.state.prefs || {}), mode: next};
          applyPrefs(); render();
        }
        await post('/api/x/prefs', {lang: lang(), mode: next}, next === 'dark' ? '🌙' : '☀️');
        return true;
      }

      /* admin */
      case 'x-admin-price':
        await post('/api/x/admin', {action: 'set_price', item_id: UI.adminItem,
          price: Math.max(0, intVal('#x-adm-price'))}, t('saved'));
        return true;
      case 'x-admin-hide': {
        const it = itemById(UI.adminItem);
        const hidden = !(it && it.hidden);
        await post('/api/x/admin', {action: 'hide', item_id: UI.adminItem, on: hidden, hidden},
          hidden ? t('hiddenNow') : t('visibleNow'));
        return true;
      }
      case 'x-admin-deal': {
        const pct = Math.max(0, Math.min(90, intVal('#x-adm-deal')));
        await post('/api/x/admin', {action: 'deal_pct', item_id: UI.adminItem, pct, deal_pct: pct}, t('saved'));
        return true;
      }
      case 'x-admin-ann': {
        const text = val('#x-adm-ann');
        await post('/api/x/admin', {action: 'announcement', text, announcement: text}, t('saved'));
        return true;
      }
      case 'x-admin-giftcode': {
        const r = await post('/api/x/admin', {action: 'gift_code',
          code: val('#x-adm-giftcode-text'),
          coins: Math.max(0, intVal('#x-adm-giftamt')),
          xp: Math.max(0, intVal('#x-adm-giftxp')),
          uses: Math.max(1, intVal('#x-adm-giftuses') || 1),
          item_ids: [...UI.giftItems],
          item_id: UI.giftItems[0] || null,
          duration_hours: intVal('#x-adm-giftexp') || 0}, null);
        const code = r && (r.code || r.gift_code);
        if (code) { UI.giftCode = String(code); UI.giftItems = []; render(); toast(`🎟️ ${UI.giftCode}`); }
        else toast(t('codeMade'));
        return true;
      }
      case 'x-code-toggle':
        await post('/api/x/admin', {action: 'gift_code_toggle', code: d.id, on: d.on === '1'}, t('saved'));
        return true;
      case 'x-code-delete':
        await post('/api/x/admin', {action: 'gift_code_delete', code: d.id}, t('saved'));
        return true;
      case 'x-admin-limited': {
        const stock = Math.max(0, intVal('#x-adm-stock'));
        const days = Math.max(1, Math.min(365, intVal('#x-adm-days') || 2));
        await post('/api/x/admin', {action: 'limited', item_id: UI.adminItem, stock, days,
          ends_at: Math.floor(Date.now() / 1000) + days * 86400}, t('saved'));
        return true;
      }
      case 'x-admin-limited-reset':
        await post('/api/x/admin', {action: 'limited_reset', item_id: UI.adminItem,
          stock: Math.max(0, intVal('#x-adm-stock')),
          days: Math.max(1, Math.min(365, intVal('#x-adm-days') || 2))}, t('saved'));
        return true;
      case 'x-admin-custom-add': {
        const name = val('#x-adm-cname');
        if (!name) { toast(t('fillFields')); return true; }
        await post('/api/x/admin', {action: 'custom_add', name,
          cat: val('#x-adm-ccat') || 'boost',
          price: Math.max(0, intVal('#x-adm-cprice')),
          desc: val('#x-adm-cdesc'),
          rarity: val('#x-adm-crar') || 'rare',
          extra: '⭐'}, t('saved'));
        return true;
      }
      case 'x-admin-custom-del':
        await post('/api/x/admin', {action: 'custom_del', item_id: UI.adminItem}, t('saved'));
        return true;
      case 'x-admin-block': {
        const v = val('#x-adm-block');
        if (!v) { toast(t('fillFields')); return true; }
        await post('/api/x/admin', {action: 'block_user', user_id: v,
          reason: val('#x-adm-block-reason')}, lang() === 'fa' ? '🚫 مسدود شد' : '🚫 Blocked');
        return true;
      }
      case 'x-admin-unblock':
        await post('/api/x/admin', {action: 'unblock_user', user_id: d.id},
          lang() === 'fa' ? '✅ رفع مسدودی شد' : '✅ Unblocked');
        return true;
      case 'x-admin-admin-add': {
        const v = val('#x-adm-admin');
        if (!v) { toast(t('fillFields')); return true; }
        await post('/api/x/admin', {action: 'admin_add', user_id: v, target: v}, t('saved'));
        return true;
      }
      case 'x-admin-admin-del':
        await post('/api/x/admin', {action: 'admin_del', user_id: d.id, target: d.id}, t('saved'));
        return true;

      default:
        return false;
    }
  } catch (e) {
    toast((e && e.message) || 'خطا');
    if (window.NOIR && window.NOIR.haptic) window.NOIR.haptic('error');
    return true;
  }
}
})();
