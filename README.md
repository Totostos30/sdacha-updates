<a id="ru"></a>

# Сдача — покупки и деньги

[![Поддержать автора](docs/screens/support.svg)](https://app.lava.top/totostos)

[English version ↓](#english)

Сколько ушло на продукты за месяц? Кто ещё не вернул деньги за обед? Сколько осталось до цели? Сдача собирает покупки, доходы, долги и накопления в одном приложении для Android.

**[Скачать APK](https://github.com/Totostos30/sdacha-updates/releases/latest)** · [Установка и обновление](#установка-и-обновление) · [Питомцы](#питомцы)

Без рекламы. Поддержать автора можно по желанию. Основные функции работают без интернета. Интерфейс доступен на русском и английском языках.

<p>
  <img src="docs/screens/history-390.png" width="23%" alt="История по дням">
  <img src="docs/screens/entry-sheet-390.png" width="23%" alt="Общая покупка">
  <img src="docs/screens/receipt-review-390.png" width="23%" alt="Проверка чека">
  <img src="docs/screens/money-390.png" width="23%" alt="Доходы">
</p>
<p>
  <img src="docs/screens/debts-390.png" width="23%" alt="Долги">
  <img src="docs/screens/stats-390.png" width="23%" alt="Статистика">
  <img src="docs/screens/family-sheet-390.png" width="23%" alt="Состав семьи">
  <img src="docs/screens/settings-390.png" width="23%" alt="Настройки">
</p>

## Возможности

**Покупки и история**

- Укажите сумму, название, категорию и дату. Если случайно закрыли форму, её можно восстановить в течение 10 секунд.
- Найдите запись по названию или сумме, отфильтруйте историю по категории или группе. Записи можно редактировать и удалять.
- Создавайте категории со своими значками и цветами. Объединяйте покупки в группы, например «Ремонт» или «Поездка», чтобы видеть общую сумму.

**Чеки и общие расходы**

- Сфотографируйте чек или выберите снимок из галереи. Для распознавания можно настроить Алису или совместимый ИИ-сервис со своим ключом.
- Проверьте суммы и назначьте категорию и участников отдельно для каждой позиции. Итог чека служит для сверки и не прибавляется к расходам второй раз.
- Разделите общую покупку поровну. Из 900 ₽ за обед на троих в ваши расходы попадут 300 ₽. Остальные доли появятся в долгах с указанием покупки.
- Если купили что-то целиком для другого человека, выберите его и снимите отметку «Я». Вся сумма станет его долгом.

**Деньги и статистика**

- Записывайте доходы, создавайте копилки с целями и отслеживайте прогресс. Перемещения в копилку и обратно учитываются отдельно от покупок и заработка.
- Ведите учёт сумм, которые дали или взяли в долг. Обычный долг можно возвращать частями, доля общей покупки погашается целиком.
- Настройте повторяющиеся платежи и напоминания для подписок и счетов.
- Сравните неделю, месяц, год или выбранные даты с предыдущим периодом. Нажмите на сектор диаграммы, чтобы увидеть сумму и долю категории.

## Питомцы

Питомец живёт поверх экранов приложения, реагирует на покупки и смену вкладок, засыпает и просыпается от касания. Реакции можно настроить или отключить.

- **Каталог.** Ищите по имени, тегам и автору, выбирайте язык реплик. Скачанный питомец работает офлайн. Когда выйдет обновление, перед заменой можно посмотреть изменения.
- **Свой персонаж.** Импортируйте картинки, лист с позами или готовый файл SDPack. Для создания персонажа с ИИ есть [инструкция для агента](skills/sdacha-pet/SKILL.md).
- **Редактор.** Настройте позы, реплики и условия их появления. Измените высоту и прозрачность, отразите персонажа, перетащите его на удобное место и закрепите.
- **Публикация.** По желанию отправьте питомца на модерацию. В разделе «Мои заявки» видны решение и комментарий модератора, если он оставлен. Одобренные питомцы попадают в публичный каталог.

## Настройки и данные

- При первом запуске выберите язык и пройдите обучение на временных примерах. Повторить его можно в настройках.
- Выберите валюту отображения, светлую или тёмную тему и одну из пяти палитр. В экспериментальных настройках есть новогоднее оформление.
- Записи хранятся на устройстве. Включите автоматические резервные копии или сохраните копию вручную. Перед сменой телефона перенесите файл копии на другое устройство.
- Для распознавания чека снимок отправляется выбранному сервису. Ключ ИИ-сервиса не входит в резервную копию. Каталог, отправка питомцев и проверка обновлений также требуют интернета.

## Установка и обновление

1. Откройте [последний выпуск](https://github.com/Totostos30/sdacha-updates/releases/latest) и скачайте файл **.apk** из раздела Assets.
2. Откройте файл на телефоне. Если Android запросит разрешение на установку из этого источника, дайте его на время установки и затем отключите.
3. При обновлении установите новую версию поверх старой. Удалять приложение не нужно. Перед обновлением рекомендуем сохранить резервную копию.

Для проверки загрузки скачайте файл **.apk.sha256** из того же выпуска. В Windows откройте PowerShell в папке загрузки и выполните команду, подставив имя скачанного файла.

```powershell
Get-FileHash .\sdacha-v1.31.3.apk -Algorithm SHA256
```

Сравните полученный хеш с первым значением в файле контрольной суммы. Если значения различаются, не устанавливайте APK.

[Все выпуски](https://github.com/Totostos30/sdacha-updates/releases) · [Сообщить о проблеме](https://github.com/Totostos30/sdacha-updates/issues)

---

<a id="english"></a>

# Sdacha — purchases and money

[Русская версия](#ru) · [Support the developer](https://app.lava.top/totostos)

How much did you spend on groceries this month? Who still owes you for lunch? How close are you to your savings goal? Sdacha keeps purchases, income, debts and savings together on Android.

**[Download the Android APK](https://github.com/Totostos30/sdacha-updates/releases/latest)** · [Installation and updates](#installation-and-updates) · [Pets](#pets)

No ads. Supporting the developer is optional. Everyday tracking works offline. The interface is available in English and Russian.

<p>
  <img src="docs/screens/history-390.png" width="23%" alt="History by day">
  <img src="docs/screens/entry-sheet-390.png" width="23%" alt="Shared purchase">
  <img src="docs/screens/receipt-review-390.png" width="23%" alt="Receipt review">
  <img src="docs/screens/money-390.png" width="23%" alt="Income">
</p>
<p>
  <img src="docs/screens/debts-390.png" width="23%" alt="Debts">
  <img src="docs/screens/stats-390.png" width="23%" alt="Statistics">
  <img src="docs/screens/family-sheet-390.png" width="23%" alt="Family members">
  <img src="docs/screens/settings-390.png" width="23%" alt="Settings">
</p>

## Features

**Purchases and history**

- Enter an amount, title, category and date. If you accidentally close the form, you have 10 seconds to restore it.
- Search by title or amount, filter by category or group, and edit or delete entries.
- Choose icons and colours for your categories. Group purchases for a trip or a renovation to see the total cost.

**Receipts and shared expenses**

- Take a photo or pick one from the gallery. Set up Alice or a compatible AI service with your own API key to recognise receipts.
- Check the amounts and assign a category and participants to each item. The receipt total is used for reconciliation, so it never counts twice.
- Split purchases equally. If lunch for three costs ₽900, only ₽300 counts towards your spending. The other shares appear under debts with a link to the purchase.
- Buying something entirely for someone else? Select them and deselect **Me**. The full amount becomes a debt they owe you.

**Money and statistics**

- Track income and set goals for savings pots. Moving money into or out of a pot is tracked separately from spending and earnings.
- Record money lent and borrowed. You can repay a regular debt in instalments. Each share of a split purchase is settled in full.
- Schedule recurring payments and reminders for subscriptions and bills.
- Compare a week, month, year or custom date range with the previous period. Tap a chart segment to see the category amount and percentage.

## Pets

Your pet appears across the app, reacts to purchases and tab changes, falls asleep and wakes up with a tap. You can customise or disable individual reactions.

- **Catalogue.** Search by name, tag or creator and choose the language of a pet’s lines. Downloaded pets work offline. Review changes before installing an update.
- **Create a pet.** Import images, a sprite sheet or an SDPack file. To create a character with AI, use the [agent instructions](skills/sdacha-pet/SKILL.md).
- **Editor.** Choose poses, lines and triggers. Adjust height and opacity, flip your pet, drag it into position and lock it in place.
- **Publishing.** Submit a pet for review if you want to share it. Check the decision and any moderator feedback in **My submissions**. Approved pets appear in the public catalogue.

## Settings and data

- Choose a language and explore the app with sample data on first launch. Replay the tour in Settings at any time.
- Pick a display currency, a light or dark theme and one of five palettes. A seasonal New Year theme is available under Experimental.
- Records stay on your device. Enable automatic backups or save a copy manually. Transfer the backup file before switching phones.
- Receipt recognition sends the image to the service you select. Your API key is excluded from backups. The catalogue, pet submissions and update checks also require an internet connection.

## Installation and updates

1. Open the [latest release](https://github.com/Totostos30/sdacha-updates/releases/latest) and download the **.apk** file under Assets.
2. Open it on your phone. If Android asks for permission to install from this source, allow it temporarily and switch it off afterwards.
3. To update, install the new APK over the existing app. Keep the existing installation and back up your data first.

To verify your download, get the **.apk.sha256** file from the same release. Open PowerShell in your Downloads folder and substitute the actual APK filename.

```powershell
Get-FileHash .\sdacha-v1.31.3.apk -Algorithm SHA256
```

Compare the hash with the first value in the checksum file. If they differ, do not install the APK.

[All releases](https://github.com/Totostos30/sdacha-updates/releases) · [Report an issue](https://github.com/Totostos30/sdacha-updates/issues) · [Back to top](#ru)
