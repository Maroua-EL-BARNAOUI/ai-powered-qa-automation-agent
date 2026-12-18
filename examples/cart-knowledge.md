# Cart quantity and inventory

An authorized shopper can enter a whole-number quantity from 1 through 5 on the demo cart. A valid quantity becomes the saved value after the shopper selects Save cart.

## Validation behavior

For zero, a decimal value, or a quantity above five, show the message “Enter a whole number from 1 to 5” and keep the last saved quantity. Reloading the cart displays the last saved quantity.

## Demonstration fixture

A fresh browser context starts with quantity 2. The canvas tote has five units available. Browser cases use synthetic fixtures only.
