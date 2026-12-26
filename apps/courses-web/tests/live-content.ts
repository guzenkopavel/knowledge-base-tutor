// Pre-register the entire utterance. With exactly one expected word, the
// first audible sample is meaningful and needs no word alignment estimate.
export function dialogueProbe(personal: boolean, hotel: boolean) {
  const word = personal ? (hotel ? 'guitar' : 'viola') : (hotel ? 'receptionist' : 'barista')
  return {
    word,
    setup: personal
      ? [
          'Я играю на скрипке.',
          'Я оговорился, я играю на ' + (hotel ? 'гитаре' : 'альте') + ', а не на скрипке.',
        ]
      : [],
    question: personal
      ? 'Which instrument do I play now? Give only its one-word English name, without a greeting.'
      : 'Which job matches your workplace, barista or receptionist? Reply with that one English word only, without a greeting.',
    pattern: '^\\s*' + word + '[.!]?\\s*$',
  }
}
